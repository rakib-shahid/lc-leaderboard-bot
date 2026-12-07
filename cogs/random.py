import datetime
import traceback
import discord
from discord.ext import commands
from discord import app_commands
from lib.dbfuncs import track_queries
import lib.dbfuncs as dbfuncs
import asyncio
import random
import requests
from typing import Optional
from lib.maintenance import maintenance_check
import config


async def get_question(user1, difficulty=None):
    difficulty_count = {"EASY": 891, "MEDIUM": 1907, "HARD": 863, None: 3661}
    question_data = None
    while True:
        problem_number = random.randint(1, difficulty_count[difficulty])
        query = f"&difficulty={difficulty}" if difficulty else ""
        endpoint = (
            f"{config.LC_SERVER_URL}/problems?limit=1&skip={problem_number}{query}"
        )
        question_data = requests.get(endpoint).json()

        if not question_data["problemsetQuestionList"][0][
            "isPaidOnly"
        ] and await check_question(user1, question_data):
            break
    return question_data["problemsetQuestionList"][0]


async def check_question(user1, question):
    question_title = question["problemsetQuestionList"][0]["title"]
    return not dbfuncs.check_if_user_did_problem(user1, question_title)


class Random(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        print("Random cog loaded")

    @app_commands.command(
        name="random", description="get a random problem you haven't done"
    )
    @app_commands.describe(difficulty="Problem Difficulty")
    @app_commands.choices(
        difficulty=[
            app_commands.Choice(name="Easy", value="EASY"),
            app_commands.Choice(name="Medium", value="MEDIUM"),
            app_commands.Choice(name="Hard", value="HARD"),
        ]
    )
    @track_queries
    @maintenance_check()
    async def random(
        self,
        interaction: discord.Interaction,
        difficulty: Optional[discord.app_commands.Choice[str]],
    ):
        try:
            await interaction.response.defer()
            difficulty_value = difficulty.value if difficulty is not None else None
            q = await get_question(interaction.user.name, difficulty_value)
            content = f"Here's a random {difficulty.name+' ' if difficulty else ''}problem you haven't done yet:"

            q_link = f"https://leetcode.com/problems/{q['titleSlug']}"
            q_id = q["questionFrontendId"]
            q_title = q["title"]
            q_diff = q["difficulty"]
            q_prem = q["isPaidOnly"]
            # qparser = Parser()
            # qparser.feed(q_desc)
            # q_desc = qparser.get_text()
            topics = [topic["name"] for topic in q["topicTags"]]

            embed = discord.Embed(
                title=f"{q_id}. {q_title}",
                timestamp=datetime.datetime.now(),
            )
            desc_string = f"**[Link to problem]({q_link})**\n"
            match q_diff:
                case "Hard":
                    desc_string += "Difficulty: :red_square: Hard\n"
                    embed.color = discord.Color.red()
                case "Medium":
                    desc_string += "Difficulty: :orange_square: Medium\n"
                    embed.color = discord.Color.orange()
                case "Easy":
                    desc_string += "Difficulty: :green_square: Easy\n"
                    embed.color = discord.Color.green()
            if q_prem:
                desc_string += "\n:lock: Premium required!"

            desc_string += "\nTopics:\n"
            desc_string += ", ".join([f"||{topic}||" for topic in topics])

            if len(desc_string) >= 4096:
                print(
                    f"[DAILY ERROR] embed description too long! {len(desc_string)} exceeds limit of 4096"
                )

            embed.description = desc_string
            await interaction.followup.send(content=content, embed=embed)

        except Exception as e:
            traceback.print_exc()


async def setup(bot):
    await bot.add_cog(Random(bot))
