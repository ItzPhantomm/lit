from __future__ import annotations

import base64
import io
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from core.crypto_store import decrypt_secret
from core.ui import COLOR_BASE, cv2_card, cv2_err, trunc
from handlers.account import fetch_channel_messages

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

        await interaction.followup.send(
            view=cv2_card(None, trunc(reply, 3400), color=COLOR_BASE, footer=self.bot.config.ai_chat_model),
            ephemeral=private,
        )

    @app_commands.command(name="summarize", description="Summarize pasted text into key points")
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
            view=cv2_card("Summary", trunc(reply, 3400), color=COLOR_BASE, footer=self.bot.config.ai_chat_model),
            ephemeral=private,
        )

    @app_commands.command(
        name="summary", description="Summarize recent messages in this chat (uses optional user token)"
    )
    async def summary(
        self,
        interaction: discord.Interaction,
        count: app_commands.Range[int, 5, 100] = 30,
        private: bool = True,
    ) -> None:
        row = await self.bot.db.get_user_token(interaction.user.id)
        if not row:
            await interaction.response.send_message(
                view=cv2_err("Connect an optional user token first via `/account token`."),
                ephemeral=True,
            )
            return
        if not interaction.channel_id:
            await interaction.response.send_message(
                view=cv2_err("Could not resolve channel ID."), ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=private)
        token = decrypt_secret(row["token_enc"])
        status, msgs = await fetch_channel_messages(self.bot, token, interaction.channel_id, count)
        if status != 200 or not msgs:
            await interaction.followup.send(
                view=cv2_err(f"Could not read channel history (`HTTP {status}`)."),
                ephemeral=True,
            )
            return

        msgs.reverse()
        transcript_lines: list[str] = []
        authors: dict[str, int] = {}
        for m in msgs:
            author = (m.get("author") or {}).get("username") or "unknown"
            content = str(m.get("content") or "").strip()
            if not content:
                continue
            authors[author] = authors.get(author, 0) + 1
            transcript_lines.append(f"{author}: {content}")

        if not transcript_lines:
            await interaction.followup.send(
                view=cv2_err("No text messages found in the fetched window."), ephemeral=True
            )
            return

        transcript = "\n".join(transcript_lines)[-12000:]
        top_authors = ", ".join(
            f"`{u}` ({n})" for u, n in sorted(authors.items(), key=lambda x: -x[1])[:4]
        )

        if self.bot.config.ai_api_key:
            summary_txt = await self.complete(
                [
                    {
                        "role": "system",
                        "content": "Summarize this Discord chat transcript concisely with bullet points of topics, decisions, and questions. No filler.",
                    },
                    {"role": "user", "content": transcript},
                ]
            )
            footer = f"{len(transcript_lines)} msgs · {self.bot.config.ai_chat_model}"
        else:
            # Clean extractive fallback when AI_API_KEY is not configured
            highlights = [l for l in transcript_lines if len(l) > 25][-8:]
            summary_txt = (
                "*AI key not set — showing key recent messages:*\n"
                + "\n".join(f"• {trunc(h, 200)}" for h in highlights)
            )
            footer = f"{len(transcript_lines)} msgs · extractive"

        await interaction.followup.send(
            view=cv2_card(
                f"Chat Summary · Last {len(transcript_lines)} msgs",
                trunc(summary_txt, 3000),
                f"**Active:** {top_authors}",
                color=COLOR_BASE,
                footer=footer,
            ),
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
            view=cv2_card("Explanation", trunc(reply, 3400), color=COLOR_BASE, footer=self.bot.config.ai_chat_model),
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
            await interaction.followup.send(view=cv2_err(f"Image error ({status}): {err}"), ephemeral=True)
            return

        item = data["data"][0]
        if "b64_json" in item:
            raw = base64.b64decode(item["b64_json"])
        elif "url" in item:
            raw = await self.bot.web.get_bytes(item["url"])
        else:
            await interaction.followup.send(view=cv2_err("Unexpected image response."), ephemeral=True)
            return

        file = discord.File(io.BytesIO(raw), filename="imagine.png")
        await interaction.followup.send(
            view=cv2_card(
                None,
                f"-# {trunc(prompt, 200)}",
                gallery_url="attachment://imagine.png",
                color=COLOR_BASE,
                footer=self.bot.config.ai_image_model,
            ),
            file=file,
            ephemeral=private,
        )


async def setup(bot: LitBot) -> None:
    await bot.add_cog(AICog(bot))
