from __future__ import annotations

import base64
import io
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from core.ui import embed, err_embed, trunc

if TYPE_CHECKING:
    from core.bot import LitBot

DEFAULT_SYSTEM = "You are a concise, direct assistant inside Discord. Avoid filler."


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class AICog(commands.GroupCog, group_name="ai", group_description="AI chat, summaries & image generation"):

    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    def _headers(self) -> dict[str, str]:
        if not self.bot.config.ai_api_key:
            raise RuntimeError("AI_API_KEY is not configured in .env.")
        return {
            "Authorization": f"Bearer {self.bot.config.ai_api_key}",
            "Content-Type": "application/json",
        }

    async def complete(self, messages: list[dict[str, str]]) -> str:
        url = f"{self.bot.config.ai_base_url}/chat/completions"
        payload = {"model": self.bot.config.ai_chat_model, "messages": messages}
        status, data = await self.bot.web.post_json(url, payload, headers=self._headers())
        if status >= 400:
            err = data.get("error", {}).get("message") if isinstance(data, dict) else str(data)
            raise RuntimeError(f"AI provider error ({status}): {err}")
        return data["choices"][0]["message"]["content"].strip()

    @app_commands.command(name="chat", description="Chat with AI (per-user conversation memory)")
    async def chat(
        self,
        interaction: discord.Interaction,
        prompt: str,
        reset: bool = False,
        private: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=private)
        uid = interaction.user.id
        if reset:
            await self.bot.db.clear_ai_history(uid)

        settings = await self.bot.db.get_settings(uid)
        sys_prompt = settings["ai_system_prompt"] or DEFAULT_SYSTEM
        history = await self.bot.db.get_ai_history(uid)
        messages = [{"role": "system", "content": sys_prompt}, *history, {"role": "user", "content": prompt}]

        reply = await self.complete(messages)
        history.extend([{"role": "user", "content": prompt}, {"role": "assistant", "content": reply}])
        await self.bot.db.save_ai_history(uid, history)

        emb = embed(description=trunc(reply, 4000), footer=self.bot.config.ai_chat_model)
        await interaction.followup.send(embed=emb, ephemeral=private)

    @app_commands.command(name="summarize", description="Summarize text into key points")
    async def summarize(
        self, interaction: discord.Interaction, text: str, private: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=private)
        reply = await self.complete(
            [
                {"role": "system", "content": "Summarize the text concisely in bullet points."},
                {"role": "user", "content": text},
            ]
        )
        await interaction.followup.send(
            embed=embed(title="Summary", description=trunc(reply, 4000)),
            ephemeral=private,
        )

    @app_commands.command(name="explain", description="Explain code or a technical concept")
    async def explain(
        self, interaction: discord.Interaction, content: str, private: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=private)
        reply = await self.complete(
            [
                {"role": "system", "content": "Explain clearly and concisely at practitioner depth."},
                {"role": "user", "content": content},
            ]
        )
        await interaction.followup.send(
            embed=embed(title="Explanation", description=trunc(reply, 4000)),
            ephemeral=private,
        )

    @app_commands.command(name="imagine", description="Generate an image from a prompt")
    async def imagine(
        self, interaction: discord.Interaction, prompt: str, private: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=private)
        url = f"{self.bot.config.ai_base_url}/images/generations"
        payload = {"model": self.bot.config.ai_image_model, "prompt": prompt, "n": 1, "size": "1024x1024"}
        status, data = await self.bot.web.post_json(url, payload, headers=self._headers())
        if status >= 400:
            err = data.get("error", {}).get("message") if isinstance(data, dict) else str(data)
            await interaction.followup.send(embed=err_embed(f"Image error ({status}): {err}"), ephemeral=True)
            return

        item = data["data"][0]
        if "b64_json" in item:
            raw = base64.b64decode(item["b64_json"])
            await interaction.followup.send(
                file=discord.File(io.BytesIO(raw), filename="imagine.png"), ephemeral=private
            )
        elif "url" in item:
            raw = await self.bot.web.get_bytes(item["url"])
            await interaction.followup.send(
                file=discord.File(io.BytesIO(raw), filename="imagine.png"), ephemeral=private
            )
        else:
            await interaction.followup.send(embed=err_embed("Unexpected image response."), ephemeral=True)


async def setup(bot: LitBot) -> None:
    await bot.add_cog(AICog(bot))
