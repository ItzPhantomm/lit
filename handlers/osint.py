from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import re
import socket
import time
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote, urljoin, urlparse

import discord
import dns.resolver
import whois
from bs4 import BeautifulSoup
from discord import app_commands
from discord.ext import commands

from core.ui import COLOR_BASE, COLOR_OK, cv2_card, cv2_err, embed, err_embed, trunc

if TYPE_CHECKING:
    from core.bot import LitBot


@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
class OsintCog(commands.GroupCog, group_name="osint", group_description="Network, registry & market lookups"):

    def __init__(self, bot: LitBot) -> None:
        self.bot = bot

    @app_commands.command(name="ip", description="Geolocation, ASN & ISP lookup for an IP/domain")
    async def ip(
        self, interaction: discord.Interaction, target: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        status, data = await self.bot.web.get_json(
            f"http://ip-api.com/json/{quote(target)}",
            params={"fields": "status,message,country,regionName,city,isp,org,as,proxy,hosting,query"},
        )
        if status != 200 or data.get("status") != "success":
            await interaction.followup.send(
                embed=err_embed(data.get("message", "Lookup failed.")), ephemeral=True
            )
            return

        lines = [
            f"**Query:** `{data.get('query')}`",
            f"**Location:** {data.get('city')}, {data.get('regionName')}, {data.get('country')}",
            f"**ISP / Org:** {data.get('isp')} / {data.get('org')}",
            f"**ASN:** `{data.get('as')}`",
            f"**Flags:** Proxy=`{data.get('proxy')}` · Hosting=`{data.get('hosting')}`",
        ]
        await interaction.followup.send(
            embed=embed(title=f"IP Lookup — {target}", description="\n".join(lines)),
            ephemeral=not public,
        )

    @app_commands.command(name="dns", description="Query DNS records for a domain")
    async def dns_lookup(
        self,
        interaction: discord.Interaction,
        domain: str,
        record_type: Literal["A", "AAAA", "MX", "TXT", "NS", "CNAME"] = "A",
        public: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=not public)

        def _resolve() -> list[str]:
            resolver = dns.resolver.Resolver()
            resolver.lifetime = 6.0
            answers = resolver.resolve(domain, record_type)
            return [r.to_text() for r in answers]

        try:
            records = await asyncio.to_thread(_resolve)
        except Exception as exc:
            await interaction.followup.send(embed=err_embed(str(exc)), ephemeral=True)
            return

        body = "\n".join(records[:20]) or "No records."
        await interaction.followup.send(
            embed=embed(title=f"DNS {record_type} — {domain}", description=f"```text\n{trunc(body, 3800)}\n```"),
            ephemeral=not public,
        )

    @app_commands.command(name="whois", description="WHOIS registration lookup for a domain")
    async def whois_lookup(
        self, interaction: discord.Interaction, domain: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        try:
            info = await asyncio.to_thread(whois.whois, domain)
        except Exception as exc:
            await interaction.followup.send(embed=err_embed(str(exc)), ephemeral=True)
            return

        def _fmt(val: object) -> str:
            if isinstance(val, list):
                return ", ".join(str(v) for v in val[:4])
            return str(val) if val else "—"

        lines = [
            f"**Registrar:** {_fmt(info.registrar)}",
            f"**Created:** {_fmt(info.creation_date)}",
            f"**Expires:** {_fmt(info.expiration_date)}",
            f"**Name Servers:** `{_fmt(info.name_servers)}`",
        ]
        await interaction.followup.send(
            embed=embed(title=f"WHOIS — {domain}", description="\n".join(lines)),
            ephemeral=not public,
        )

    @app_commands.command(name="github", description="Inspect a GitHub user or owner/repo")
    async def github(
        self, interaction: discord.Interaction, target: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        target = target.strip().strip("/")
        if "/" in target:
            status, data = await self.bot.web.get_json(f"https://api.github.com/repos/{target}")
            if status != 200:
                await interaction.followup.send(embed=err_embed(f"Repo `{target}` not found."), ephemeral=True)
                return
            lines = [
                data.get("description") or "No description.",
                "",
                f"**Stars:** `{data.get('stargazers_count', 0):,}` · **Forks:** `{data.get('forks_count', 0):,}` · **Issues:** `{data.get('open_issues_count', 0):,}`",
                f"**Language:** `{data.get('language') or '—'}` · **License:** `{(data.get('license') or {}).get('spdx_id', '—')}`",
                f"**URL:** {data.get('html_url')}",
            ]
            await interaction.followup.send(
                embed=embed(title=data["full_name"], description="\n".join(lines)),
                ephemeral=not public,
            )
        else:
            status, data = await self.bot.web.get_json(f"https://api.github.com/users/{quote(target)}")
            if status != 200:
                await interaction.followup.send(embed=err_embed(f"User `{target}` not found."), ephemeral=True)
                return
            lines = [
                data.get("bio") or "No bio.",
                "",
                f"**Repos:** `{data.get('public_repos', 0)}` · **Followers:** `{data.get('followers', 0):,}` · **Following:** `{data.get('following', 0):,}`",
                f"**URL:** {data.get('html_url')}",
            ]
            emb = embed(title=data.get("name") or data["login"], description="\n".join(lines))
            if data.get("avatar_url"):
                emb.set_thumbnail(url=data["avatar_url"])
            await interaction.followup.send(embed=emb, ephemeral=not public)

    @app_commands.command(name="npm", description="Look up an npm package")
    async def npm(
        self, interaction: discord.Interaction, package: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        status, data = await self.bot.web.get_json(f"https://registry.npmjs.org/{quote(package, safe='@/')}/latest")
        if status != 200:
            await interaction.followup.send(embed=err_embed(f"Package `{package}` not found."), ephemeral=True)
            return
        lines = [
            data.get("description") or "No description.",
            "",
            f"**Version:** `{data.get('version')}` · **License:** `{data.get('license', '—')}`",
            f"**Registry:** https://www.npmjs.com/package/{package}",
        ]
        await interaction.followup.send(
            embed=embed(title=f"npm — {data.get('name', package)}", description="\n".join(lines)),
            ephemeral=not public,
        )

    @app_commands.command(name="pypi", description="Look up a PyPI package")
    async def pypi(
        self, interaction: discord.Interaction, package: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        status, data = await self.bot.web.get_json(f"https://pypi.org/pypi/{quote(package)}/json")
        if status != 200:
            await interaction.followup.send(embed=err_embed(f"Package `{package}` not found."), ephemeral=True)
            return
        info = data["info"]
        lines = [
            info.get("summary") or "No summary.",
            "",
            f"**Version:** `{info.get('version')}` · **Requires Python:** `{info.get('requires_python') or '—'}`",
            f"**URL:** {info.get('project_url')}",
        ]
        await interaction.followup.send(
            embed=embed(title=f"PyPI — {info.get('name', package)}", description="\n".join(lines)),
            ephemeral=not public,
        )

    @app_commands.command(name="crypto", description="Live cryptocurrency price via CoinGecko")
    async def crypto(
        self, interaction: discord.Interaction, coin: str, currency: str = "usd", public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        cid = coin.strip().lower()
        cur = currency.strip().lower()
        status, data = await self.bot.web.get_json(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": cid, "vs_currencies": cur, "include_24hr_change": "true"},
        )
        if status != 200 or cid not in data or cur not in data[cid]:
            await interaction.followup.send(
                embed=err_embed(f"Coin `{cid}` not found (use CoinGecko ID, e.g. `bitcoin`, `solana`)."),
                ephemeral=True,
            )
            return
        price = data[cid][cur]
        chg = data[cid].get(f"{cur}_24h_change")
        chg_str = f" (`{chg:+.2f}%` 24h)" if isinstance(chg, (int, float)) else ""
        await interaction.followup.send(
            embed=embed(title=f"{cid.title()} ({cur.upper()})", description=f"**{price:,} {cur.upper()}**{chg_str}"),
            ephemeral=not public,
        )

    @app_commands.command(name="fx", description="Convert fiat currencies (ECB rates)")
    async def fx(
        self,
        interaction: discord.Interaction,
        amount: float,
        from_currency: str,
        to_currency: str,
        public: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        src = from_currency.strip().upper()
        dst = to_currency.strip().upper()
        status, data = await self.bot.web.get_json(
            "https://api.frankfurter.app/latest",
            params={"amount": amount, "from": src, "to": dst},
        )
        if status != 200 or dst not in data.get("rates", {}):
            await interaction.followup.send(embed=err_embed("Currency conversion failed."), ephemeral=True)
            return
        converted = data["rates"][dst]
        await interaction.followup.send(
            embed=embed(title="FX Conversion", description=f"`{amount:,.2f} {src}` = **`{converted:,.4f} {dst}`**"),
            ephemeral=not public,
        )

    @app_commands.command(name="unshorten", description="Trace HTTP redirects for a shortened URL")
    async def unshorten(
        self, interaction: discord.Interaction, url: str, public: bool = False
    ) -> None:
        if not url.startswith(("http://", "https://")):
            await interaction.response.send_message(
                embed=err_embed("URL must start with `http://` or `https://`."), ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=not public)
        chain = await self.bot.web.unshorten(url)
        steps = "\n".join(f"{i + 1}. `{u}`" for i, u in enumerate(chain))
        await interaction.followup.send(
            embed=embed(title="Redirect Chain", description=trunc(steps, 3900)),
            ephemeral=not public,
        )

    @app_commands.command(name="roblox", description="Look up a Roblox user profile")
    async def roblox(
        self, interaction: discord.Interaction, username: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        status, data = await self.bot.web.post_json(
            "https://users.roblox.com/v1/usernames/users",
            {"usernames": [username.strip()], "excludeBannedUsers": False},
        )
        users = data.get("data", []) if status == 200 and isinstance(data, dict) else []
        if not users:
            await interaction.followup.send(embed=err_embed(f"Roblox user `{username}` not found."), ephemeral=True)
            return

        uid = users[0]["id"]
        _, profile = await self.bot.web.get_json(f"https://users.roblox.com/v1/users/{uid}")
        _, thumb = await self.bot.web.get_json(
            "https://thumbnails.roblox.com/v1/users/avatar-headshot",
            params={"userIds": uid, "size": "420x420", "format": "Png"},
        )
        lines = [
            f"**ID:** `{uid}`",
            f"**Display:** {profile.get('displayName', '—')}",
            f"**Created:** `{str(profile.get('created', '—'))[:10]}` · **Banned:** `{profile.get('isBanned', False)}`",
        ]
        if profile.get("description"):
            lines.append(f"**Bio:** {trunc(profile['description'], 300)}")
        emb = embed(title=f"Roblox — {profile.get('name', username)}", description="\n".join(lines))
        t_data = thumb.get("data", []) if isinstance(thumb, dict) else []
        if t_data and t_data[0].get("imageUrl"):
            emb.set_thumbnail(url=t_data[0]["imageUrl"])
        await interaction.followup.send(embed=emb, ephemeral=not public)

    @app_commands.command(name="minecraft", description="Full Minecraft Java profile, skin, model & cape lookup")
    async def minecraft(
        self, interaction: discord.Interaction, username: str, public: bool = False
    ) -> None:
        await interaction.response.defer(ephemeral=not public)
        name_q = username.strip()
        status, data = await self.bot.web.get_json(
            f"https://api.mojang.com/users/profiles/minecraft/{quote(name_q)}"
        )
        if status != 200 or not isinstance(data, dict) or not data.get("id"):
            await interaction.followup.send(
                view=cv2_err(f"Minecraft user `{name_q}` not found."), ephemeral=True
            )
            return

        raw_uuid = data["id"]
        real_name = data.get("name", name_q)
        dashed_uuid = (
            f"{raw_uuid[:8]}-{raw_uuid[8:12]}-{raw_uuid[12:16]}-{raw_uuid[16:20]}-{raw_uuid[20:]}"
            if len(raw_uuid) == 32
            else raw_uuid
        )

        skin_model = "Classic"
        skin_url: str | None = None
        mojang_cape_url: str | None = None
        try:
            s_stat, prof = await self.bot.web.get_json(
                f"https://sessionserver.mojang.com/session/minecraft/profile/{raw_uuid}"
            )
            if s_stat == 200 and isinstance(prof, dict):
                for prop in prof.get("properties", []):
                    if prop.get("name") == "textures" and prop.get("value"):
                        decoded = json.loads(base64.b64decode(prop["value"]).decode())
                        tex = decoded.get("textures", {})
                        if "SKIN" in tex:
                            skin_url = tex["SKIN"].get("url")
                            if tex["SKIN"].get("metadata", {}).get("model") == "slim":
                                skin_model = "Slim (Alex)"
                        if "CAPE" in tex:
                            mojang_cape_url = tex["CAPE"].get("url")
        except Exception:
            pass

        optifine_cape = False
        optifine_url = f"http://s.optifine.net/capes/{quote(real_name)}.png"
        try:
            async with self.bot.web.session.head(optifine_url, allow_redirects=True) as r:
                optifine_cape = r.status == 200
        except Exception:
            pass

        capes: list[str] = []
        if mojang_cape_url:
            capes.append("Mojang")
        if optifine_cape:
            capes.append("OptiFine")
        cape_label = ", ".join(capes) if capes else "None"

        meta = (
            f"**Username:** `{real_name}`\n"
            f"**UUID:** `{dashed_uuid}`\n"
            f"**Compact:** `{raw_uuid}`\n"
            f"**Skin Model:** `{skin_model}` · **Cape:** `{cape_label}`"
        )
        row = discord.ui.ActionRow(
            discord.ui.Button(label="NameMC", url=f"https://namemc.com/profile/{real_name}"),
        )
        if skin_url:
            row.add_item(discord.ui.Button(label="Skin PNG", url=skin_url))
        if mojang_cape_url:
            row.add_item(discord.ui.Button(label="Mojang Cape", url=mojang_cape_url))
        elif optifine_cape:
            row.add_item(discord.ui.Button(label="OptiFine Cape", url=optifine_url))

        view = cv2_card(
            f"Minecraft — {real_name}",
            meta,
            thumbnail_url=f"https://mc-heads.net/avatar/{raw_uuid}/256",
            gallery_url=f"https://mc-heads.net/body/{raw_uuid}/256",
            action_row=row,
            color=COLOR_OK,
            footer="mojang · mc-heads",
        )
        await interaction.followup.send(view=view, ephemeral=not public)

    @app_commands.command(name="crawl", description="Crawl a site for metadata, tech stack, headers & structure")
    async def crawl(
        self, interaction: discord.Interaction, url: str, public: bool = False
    ) -> None:
        raw_url = url.strip()
        if not raw_url.startswith(("http://", "https://")):
            raw_url = f"https://{raw_url}"
        parsed = urlparse(raw_url)
        host = parsed.hostname
        if not host:
            await interaction.response.send_message(view=cv2_err("Invalid URL."), ephemeral=True)
            return

        await interaction.response.send_message(
            view=cv2_card(f"Crawl — {host}", "**◌ Resolving DNS…**\nChecking target address.", footer="crawler", timeout=None),
            ephemeral=not public,
        )
        msg = await interaction.original_response()

        def _resolve_public(h: str) -> tuple[bool, str]:
            infos = socket.getaddrinfo(h, None)
            if not infos:
                return False, ""
            first_ip = infos[0][4][0]
            for info in infos:
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    return False, first_ip
            return True, first_ip

        try:
            ok_host, resolved_ip = await asyncio.to_thread(_resolve_public, host)
        except Exception as exc:
            await msg.edit(view=cv2_err(f"DNS lookup failed: `{exc}`"))
            return
        if not ok_host:
            await msg.edit(view=cv2_err("Target resolves to a non-public IP address."))
            return

        await msg.edit(
            view=cv2_card(
                f"Crawl — {host}",
                f"**◌ Fetching page…**\n`{resolved_ip}` · `{trunc(raw_url, 80)}`",
                footer="crawler",
                timeout=None,
            )
        )

        t0 = time.perf_counter()
        try:
            async with self.bot.web.session.get(raw_url, allow_redirects=True) as resp:
                status = resp.status
                final_url = str(resp.url)
                hops = len(resp.history)
                headers = resp.headers
                ctype = headers.get("Content-Type", "unknown")
                body_bytes = await resp.content.read(1_500_000)
        except Exception as exc:
            await msg.edit(view=cv2_err(f"Fetch failed: `{exc}`"))
            return
        elapsed_ms = round((time.perf_counter() - t0) * 1000)

        await msg.edit(
            view=cv2_card(
                f"Crawl — {urlparse(final_url).hostname or host}",
                f"**◌ Parsing DOM, headers & stack…**\nHTTP `{status}` · `{elapsed_ms}ms` · `{len(body_bytes)/1024:.1f} KB`",
                footer="crawler",
                timeout=None,
            )
        )

        origin = f"{urlparse(final_url).scheme}://{urlparse(final_url).netloc}"
        robots_status = "—"
        sitemap_status = "—"
        try:
            async with self.bot.web.session.head(f"{origin}/robots.txt", allow_redirects=True) as r:
                robots_status = str(r.status)
        except Exception:
            pass
        try:
            async with self.bot.web.session.head(f"{origin}/sitemap.xml", allow_redirects=True) as r:
                sitemap_status = str(r.status)
        except Exception:
            pass

        def _parse(html_bytes: bytes, base: str, hdrs: dict[str, str]) -> dict[str, object]:
            text_raw = html_bytes.decode("utf-8", errors="replace")
            soup = BeautifulSoup(text_raw, "html.parser")
            title = (soup.title.string.strip() if soup.title and soup.title.string else "") or "—"

            def meta(key: str) -> str:
                tag = soup.find("meta", attrs={"name": key}) or soup.find("meta", attrs={"property": key})
                return str(tag.get("content", "")).strip() if tag else ""

            desc = meta("og:description") or meta("description") or "—"
            og_image = meta("og:image")
            if og_image:
                og_image = urljoin(base, og_image)
            canonical_tag = soup.find("link", rel="canonical")
            canonical = str(canonical_tag.get("href", "")).strip() if canonical_tag else ""
            html_tag = soup.find("html")
            lang = str(html_tag.get("lang", "")).strip() if html_tag else ""
            viewport = bool(soup.find("meta", attrs={"name": "viewport"}))

            # Tech stack fingerprinting
            lower_html = text_raw.lower()
            hdr_blob = " ".join(f"{k}:{v}" for k, v in hdrs.items()).lower()
            tech: list[str] = []
            checks = (
                ("Cloudflare", "cf-ray" in hdr_blob or "cloudflare" in hdr_blob),
                ("Vercel", "x-vercel-id" in hdr_blob or "vercel" in hdr_blob),
                ("Netlify", "x-nf-request-id" in hdr_blob or "netlify" in hdr_blob),
                ("nginx", "server:nginx" in hdr_blob or "nginx" in hdrs.get("server", "").lower()),
                ("Apache", "apache" in hdrs.get("server", "").lower()),
                ("Next.js", "__next_data__" in lower_html or "/_next/" in lower_html),
                ("React", "data-reactroot" in lower_html or "react-dom" in lower_html),
                ("WordPress", "wp-content/" in lower_html or "wp-includes/" in lower_html),
                ("Shopify", "cdn.shopify.com" in lower_html),
                ("Tailwind", "tailwindcss" in lower_html),
                ("Google Analytics", "googletagmanager.com" in lower_html or "gtag(" in lower_html),
                ("Stripe", "js.stripe.com" in lower_html),
            )
            for label, matched in checks:
                if matched:
                    tech.append(label)

            base_host = (urlparse(base).hostname or "").lower()
            links = soup.find_all("a", href=True)
            ext_links: list[str] = []
            internal = 0
            for a in links:
                href = urljoin(base, str(a["href"]))
                if not href.startswith(("http://", "https://")):
                    continue
                lh = (urlparse(href).hostname or "").lower()
                if lh == base_host:
                    internal += 1
                elif href not in ext_links and len(ext_links) < 6:
                    ext_links.append(href)

            emails = sorted(
                {
                    e
                    for e in re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", soup.get_text(" "))
                    if not e.lower().endswith((".png", ".jpg", ".svg", ".webp"))
                }
            )[:5]

            return {
                "title": title,
                "desc": desc,
                "og_image": og_image if og_image.startswith("http") else "",
                "canonical": canonical,
                "lang": lang or "—",
                "viewport": viewport,
                "tech": tech,
                "emails": emails,
                "h1": len(soup.find_all("h1")),
                "h2": len(soup.find_all("h2")),
                "links_total": len(links),
                "links_internal": internal,
                "links_external": len(links) - internal,
                "images": len(soup.find_all("img")),
                "scripts": len(soup.find_all("script")),
                "forms": len(soup.find_all("form")),
                "top_external": ext_links,
            }

        is_html = "html" in ctype.lower()
        hdr_dict = {k.lower(): v for k, v in headers.items()}
        info = await asyncio.to_thread(_parse, body_bytes, final_url, hdr_dict) if is_html else None

        sec_checks = (
            ("HSTS", bool(headers.get("Strict-Transport-Security"))),
            ("CSP", bool(headers.get("Content-Security-Policy"))),
            ("XFO", bool(headers.get("X-Frame-Options"))),
            ("XCTO", bool(headers.get("X-Content-Type-Options"))),
            ("RP", bool(headers.get("Referrer-Policy"))),
            ("PP", bool(headers.get("Permissions-Policy"))),
        )
        sec_score = sum(1 for _, ok in sec_checks if ok)
        grade = {6: "A+", 5: "A", 4: "B", 3: "C", 2: "D"}.get(sec_score, "F")
        sec_flags = "  ".join(f"`{'✓' if ok else '✗'} {name}`" for name, ok in sec_checks)

        net_block = (
            f"**HTTP:** `{status}` ({hops} redirects) · **IP:** `{resolved_ip}` · **Time:** `{elapsed_ms}ms` · **Size:** `{len(body_bytes)/1024:.1f} KB`\n"
            f"**Server:** `{headers.get('Server', 'hidden')}` · **Type:** `{ctype.split(';')[0]}` · **robots.txt:** `{robots_status}` · **sitemap:** `{sitemap_status}`\n"
            f"**Security ({grade} · {sec_score}/6):** {sec_flags}"
        )

        sections = [net_block]
        thumb_url: str | None = None
        if info:
            meta_block = (
                f"**Title:** {trunc(str(info['title']), 160)}\n"
                f"**Description:** {trunc(str(info['desc']), 260)}\n"
                f"**Lang:** `{info['lang']}` · **Mobile Viewport:** `{'Yes' if info['viewport'] else 'No'}`"
            )
            if info["canonical"]:
                meta_block += f"\n**Canonical:** `{trunc(str(info['canonical']), 140)}`"
            sections.insert(0, meta_block)

            tech_list = info["tech"]
            tech_str = ", ".join(f"`{t}`" for t in tech_list) if isinstance(tech_list, list) and tech_list else "`None detected`"
            dom_block = (
                f"**Stack:** {tech_str}\n"
                f"**DOM:** `H1:{info['h1']}` · `H2:{info['h2']}` · `IMG:{info['images']}` · `JS:{info['scripts']}` · `FORM:{info['forms']}`\n"
                f"**Links:** `{info['links_total']}` total (`{info['links_internal']}` internal · `{info['links_external']}` external)"
            )
            if info["emails"]:
                dom_block += "\n**Emails:** " + ", ".join(f"`{e}`" for e in info["emails"])
            sections.append(dom_block)

            top_ext = info["top_external"]
            if isinstance(top_ext, list) and top_ext:
                sections.append("**External Links**\n" + "\n".join(f"• `{trunc(u, 90)}`" for u in top_ext[:5]))
            if info["og_image"]:
                thumb_url = str(info["og_image"])

        row = discord.ui.ActionRow(discord.ui.Button(label="Open Site", url=final_url))
        if robots_status == "200":
            row.add_item(discord.ui.Button(label="robots.txt", url=f"{origin}/robots.txt"))
        title_label = f"Crawl — {urlparse(final_url).hostname or host}"
        view = cv2_card(
            title_label,
            *sections,
            color=COLOR_OK if 200 <= status < 400 else COLOR_BASE,
            thumbnail_url=thumb_url,
            action_row=row,
            footer=f"grade {grade} · {status}",
        )
        await msg.edit(view=view)


async def setup(bot: LitBot) -> None:
    await bot.add_cog(OsintCog(bot))
