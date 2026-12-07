# paypal orders flow for a discord bot (no frontend)
# comments short + lowercase
import discord
import traceback
import asyncio
import config
from discord.ext import commands
from discord import app_commands
import aiohttp
import base64
import logging
from decimal import Decimal, ROUND_HALF_UP
from lib.dbfuncs import track_queries
from lib.maintenance import maintenance_check
import lib.dbfuncs as dbfuncs

# -------- logging --------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)


# -------- paypal helpers --------
def _pp_base(sandbox: bool) -> str:
    return "https://api-m.sandbox.paypal.com" if sandbox else "https://api-m.paypal.com"


async def get_access_token(session, client_id, secret, sandbox=True):
    base = _pp_base(sandbox)
    url = f"{base}/v1/oauth2/token"
    auth = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    headers = {
        "Authorization": f"Basic {auth}",
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {"grant_type": "client_credentials"}
    async with session.post(url, headers=headers, data=data) as r:
        j = await r.json()
        if r.status != 200:
            logging.error(f"oauth failed {r.status}: {j}")
            raise RuntimeError(f"oauth failed {r.status}: {j}")
        return j["access_token"]


async def create_order(session, token, amount_str, discord_user_id, sandbox=True):
    base = _pp_base(sandbox)
    url = f"{base}/v2/checkout/orders"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    payload = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "amount": {"currency_code": "USD", "value": amount_str},
                "custom_id": str(discord_user_id),
            }
        ],
        "application_context": {
            "brand_name": "LCLeaderboard",
            "landing_page": "LOGIN",
            "user_action": "PAY_NOW",
            "shipping_preference": "NO_SHIPPING",
        },
    }
    async with session.post(url, headers=headers, json=payload) as r:
        data = await r.json()
        if r.status != 201:
            logging.error(f"order create failed: {data}")
            return None
        approve = next(
            (l["href"] for l in data.get("links", []) if l.get("rel") == "approve"),
            None,
        )
        return {"id": data["id"], "approve": approve}


async def get_order(session, token, order_id, sandbox=True):
    base = _pp_base(sandbox)
    url = f"{base}/v2/checkout/orders/{order_id}"
    headers = {"Authorization": f"Bearer {token}"}
    async with session.get(url, headers=headers) as r:
        data = await r.json()
        if r.status != 200:
            logging.error(f"get order failed: {data}")
            return None
        return data


async def capture_order(session, token, order_id, sandbox=True):
    base = _pp_base(sandbox)
    url = f"{base}/v2/checkout/orders/{order_id}/capture"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    async with session.post(url, headers=headers, json={}) as r:
        data = await r.json()
        if r.status not in (200, 201):
            logging.error(f"capture failed: {data}")
            return None
        return data


def _to_money(value: float) -> str:
    return str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# -------- discord ui --------
class PayButtonView(discord.ui.View):
    def __init__(self, url: str):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="Pay with PayPal", url=url))


# -------- cog --------
class Buy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.sandbox = False  # set False for live

    @commands.Cog.listener()
    async def on_ready(self):
        logging.info("buy cog loaded")

    @app_commands.command(name="p2w", description="Buy points.")
    @app_commands.describe(
        leetcode_user="LeetCode account to buy points for.",
        points="Whole number of points to buy (1 point = $1).",
    )
    @track_queries
    @maintenance_check()
    async def buypoints(
        self, interaction: discord.Interaction, leetcode_user: str, points: int
    ):
        await interaction.response.defer(ephemeral=True)

        if points <= 0 or points > 500:
            await interaction.followup.send(
                "Please enter a whole number of points between 1 and 500.",
                ephemeral=True,
            )
            return

        amount_str = _to_money(points)

        try:
            async with aiohttp.ClientSession() as session:
                token = await get_access_token(
                    session, config.PAYPAL_CLIENT, config.PAYPAL_SECRET, self.sandbox
                )

                order = await create_order(
                    session, token, amount_str, interaction.user.id, self.sandbox
                )
                if not order:
                    await interaction.followup.send(
                        "Could not create a PayPal order. Please try again shortly.",
                        ephemeral=True,
                    )
                    return

                approve = order["approve"]
                order_id = order["id"]
                if not approve:
                    await interaction.followup.send(
                        "Could not retrieve the approval link. Please try again.",
                        ephemeral=True,
                    )
                    return

                embed = discord.Embed(
                    title="Checkout — LCLeaderboard",
                    description=f"Please approve your payment for **{points} point(s)**.\nAmount: **${amount_str} USD**.",
                    color=discord.Color.blurple(),
                )
                embed.set_footer(
                    text="You have up to 2 minutes before this session times out. no refunds (unless you ask politely)"
                )
                view = PayButtonView(url=approve)

                await interaction.followup.send(embed=embed, view=view, ephemeral=True)
                logging.info(
                    f"sent approve link for order {order_id} to user {interaction.user.id}"
                )

                # poll for up to 2 minutes (8 x 15s)
                for _ in range(8):
                    await asyncio.sleep(15)
                    od = await get_order(session, token, order_id, self.sandbox)
                    if not od:
                        continue
                    status = od.get("status")
                    if status == "APPROVED":
                        cap = await capture_order(
                            session, token, order_id, self.sandbox
                        )
                        if cap:
                            pu = cap.get("purchase_units", [])
                            ok = False
                            if pu:
                                pays = pu[0].get("payments", {})
                                caps = pays.get("captures", []) or []
                                ok = any(c.get("status") == "COMPLETED" for c in caps)
                            if ok:
                                try:
                                    dbfuncs.add_points(None, leetcode_user, points)
                                except Exception as e:
                                    logging.error(f"db add_points failed: {e}")

                                success = discord.Embed(
                                    title="Payment Successful",
                                    description=f"Thank you! Your payment of **${amount_str}** was captured.\n**{points} point(s)** have been credited to **{leetcode_user}**.",
                                    color=discord.Color.green(),
                                )
                                await interaction.followup.send(
                                    embed=success,
                                    ephemeral=True,
                                )
                                logging.info(
                                    f"capture ok order {order_id} user {interaction.user.id}"
                                )
                                return

                    elif status == "COMPLETED":
                        try:
                            dbfuncs.add_points(None, leetcode_user, points)
                        except Exception as e:
                            logging.error(f"db add_points failed: {e}")

                        success = discord.Embed(
                            title="Payment Successful",
                            description=f"Thank you! Your payment of **${amount_str}** was captured.\n**{points} point(s)** have been credited to **{leetcode_user}**.",
                            color=discord.Color.green(),
                        )
                        await interaction.followup.send(
                            embed=success,
                            ephemeral=True,
                        )
                        logging.info(
                            f"completed state seen order {order_id} user {interaction.user.id}"
                        )
                        return

                fail = discord.Embed(
                    title="Payment Not Detected",
                    description="I did not detect a completed payment within 2 minutes. If you completed the payment, please try again or contact support with your Order ID.",
                    color=discord.Color.red(),
                )
                await interaction.followup.send(
                    embed=fail,
                    ephemeral=True,
                )
                logging.warning(
                    f"payment timeout for order {order_id} user {interaction.user.id}"
                )

        except Exception:
            traceback.print_exc()
            err = discord.Embed(
                title="Unexpected Error",
                description="Something went wrong while processing your payment. Please try again.",
                color=discord.Color.red(),
            )
            await interaction.followup.send(
                embed=err,
                ephemeral=True,
            )
            logging.error("unexpected error in buypoints")


async def setup(bot):
    await bot.add_cog(Buy(bot))
