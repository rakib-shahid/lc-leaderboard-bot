import datetime
import traceback
import discord
from discord.ext import commands
from discord import app_commands
from lib.dbfuncs import track_queries
import requests
from typing import Optional
from lib.maintenance import maintenance_check
import csv
import io
import requests
import config

GITHUB_TREE_BASE = "https://github.com/snehasishroy/leetcode-companywise-interview-questions/tree/master"
GITHUB_RAW_BASE = "https://raw.githubusercontent.com/snehasishroy/leetcode-companywise-interview-questions/refs/heads/master"

TIMEFRAME_MAP = {
    "1M": "thirty-days.csv",
    "3M": "three-months.csv",
    "6M": "six-months.csv",
    "6M+": "more-than-six-months.csv",
    "AT": "all.csv",
}

DIFFICULTY_ORDER = {"EASY": 0, "MEDIUM": 1, "HARD": 2}
DIFFICULTY_EMOJI = {
    "EASY": "🟩",
    "MEDIUM": "🟨",
    "HARD": "🟥",
}


async def get_question(company: str, time_window: str):
    folder_name = company.strip().lower().replace(" ", "-")
    tree_url = f"{GITHUB_TREE_BASE}/{folder_name}"

    resp = requests.get(tree_url)
    if resp.status_code != 200 or "404 - page not found" in resp.text:
        return None, None

    filename = TIMEFRAME_MAP.get(time_window)
    if filename is None:
        return [], folder_name

    csv_url = f"{GITHUB_RAW_BASE}/{folder_name}/{filename}"

    csv_resp = requests.get(csv_url)
    if csv_resp.status_code != 200:
        return [], folder_name

    csv_text = csv_resp.text
    reader = csv.DictReader(io.StringIO(csv_text))

    questions = []
    for row in reader:
        questions.append(
            {
                "difficulty": row["Difficulty"].upper(),
                "title": row["Title"],
                "link": row["URL"],
            }
        )

    questions.sort(key=lambda q: DIFFICULTY_ORDER.get(q["difficulty"], 99))
    return questions, folder_name


class Company(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        print("Company cog loaded")

    @app_commands.command(name="company", description="get company tagged questions!")
    @app_commands.describe(company="Company Name")
    @app_commands.describe(timeframe="Time Window")
    @app_commands.choices(
        timeframe=[
            app_commands.Choice(name="Past Month", value="1M"),
            app_commands.Choice(name="Past 3 Months", value="3M"),
            app_commands.Choice(name="Past 6 months", value="6M"),
            app_commands.Choice(name="More than 6 months", value="6M+"),
            app_commands.Choice(name="All time", value="AT"),
        ]
    )
    @track_queries
    @maintenance_check()
    async def company(
        self,
        interaction: discord.Interaction,
        company: str,
        timeframe: discord.app_commands.Choice[str],
    ):
        try:
            await interaction.response.defer()

            time_key = timeframe.value
            questions, folder_name = await get_question(company, time_key)

            clean_company = company.strip().title()
            logo_url = f"https://img.logo.dev/name/{clean_company}?token={config.LOGOS_KEY}".replace(
                " ", "%20"
            )
            print(logo_url)

            if questions is None:
                embed = discord.Embed(
                    title="Company Not Found",
                    description=f"Company **{company}** does not exist in the dataset.\nCheck your spelling.",
                    color=discord.Color.red(),
                )
                embed.set_thumbnail(url=logo_url)
                await interaction.followup.send(embed=embed)
                return

            if not questions:
                embed = discord.Embed(
                    title=f"No Questions Found",
                    description=f"No questions available for **{clean_company}** in that timeframe.",
                    color=discord.Color.orange(),
                )
                embed.set_thumbnail(url=logo_url)
                await interaction.followup.send(embed=embed)
                return

            desc = ""
            txt_lines = []

            for q in questions:
                emoji = DIFFICULTY_EMOJI.get(q["difficulty"], "⬜")
                desc += f"{emoji} [{q['title']}]({q['link']})\n"
                txt_lines.append(f"{q['difficulty']} - {q['title']}: {q['link']}")

            if len(desc) > 4000:
                filename = f"{clean_company}TaggedLC.txt"
                file_content = "\n".join(txt_lines)
                discord_file = discord.File(
                    fp=io.BytesIO(file_content.encode("utf-8")), filename=filename
                )
                embed = discord.Embed(
                    title=f"{clean_company} — {timeframe.name}",
                    description=f"See attached file for {clean_company} tagged questions.",
                    color=discord.Color.blue(),
                    timestamp=datetime.datetime.utcnow(),
                )
                embed.set_thumbnail(url=logo_url)
                await interaction.followup.send(embed=embed, file=discord_file)
                return

            embed = discord.Embed(
                title=f"{clean_company} — {timeframe.name}",
                description=desc,
                color=discord.Color.blue(),
                timestamp=datetime.datetime.utcnow(),
            )
            embed.set_thumbnail(url=logo_url)

            await interaction.followup.send(embed=embed)

        except Exception:
            traceback.print_exc()


async def setup(bot):
    await bot.add_cog(Company(bot))
