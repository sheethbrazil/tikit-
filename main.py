import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

import discord
from discord import app_commands

# =========================
# HARD-CODED IDs (as you requested)
# =========================
GUILD_ID = 1407568064987533473
TICKET_CATEGORY_ID = 1468769662841126955
TICKET_PANEL_CHANNEL_ID = 1468769718029779146
SUPPORT_ROLE_ID = 1477411291856638044
RATING_CHANNEL_ID = 1477410714158371050
VOICE_CHANNEL_ID = 1476550088636633234

# =========================
# Images (your links)
# =========================
SUCCESS_IMG = "https://cdn.discordapp.com/attachments/1471962615008854281/1477418915918516386/copyright-success.png"
WAIT_IMG = "https://media.discordapp.net/attachments/1471962615008854281/1477418916195336263/copyright-wait.png"

# =========================
# Style
# =========================
EMBED_COLOR = 0x7208F5

# =========================
# DB
# =========================
DB_PATH = "tickets.db"


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA synchronous=NORMAL;")
    return con


def db_init():
    con = db()
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS meta(
            k TEXT PRIMARY KEY,
            v TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS tickets(
            ticket_id INTEGER PRIMARY KEY,
            channel_id INTEGER UNIQUE NOT NULL,
            opener_id INTEGER NOT NULL,
            type TEXT NOT NULL,
            reason TEXT NOT NULL,
            opened_at TEXT NOT NULL,
            claimer_id INTEGER,
            closed_by INTEGER,
            closed_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ratings(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            staff_id INTEGER NOT NULL,
            stars INTEGER NOT NULL,
            rated_at TEXT NOT NULL
        )
    """)

    row = cur.execute("SELECT v FROM meta WHERE k='ticket_counter'").fetchone()
    if not row:
        cur.execute("INSERT INTO meta(k,v) VALUES('ticket_counter','0')")
    con.commit()
    con.close()


def next_ticket_id() -> int:
    con = db()
    cur = con.cursor()
    cur.execute("UPDATE meta SET v = CAST(v AS INTEGER) + 1 WHERE k='ticket_counter'")
    con.commit()
    row = cur.execute("SELECT v FROM meta WHERE k='ticket_counter'").fetchone()
    con.close()
    return int(row[0])


def ticket_insert(ticket_id: int, channel_id: int, opener_id: int, ttype: str, reason: str, opened_at: str):
    con = db()
    con.execute("""
        INSERT INTO tickets(ticket_id, channel_id, opener_id, type, reason, opened_at)
        VALUES(?,?,?,?,?,?)
    """, (ticket_id, channel_id, opener_id, ttype, reason, opened_at))
    con.commit()
    con.close()


def ticket_get_by_channel(channel_id: int) -> Optional[Tuple]:
    con = db()
    row = con.execute("""
        SELECT ticket_id, channel_id, opener_id, type, reason, opened_at, claimer_id, closed_by, closed_at
        FROM tickets
        WHERE channel_id = ?
    """, (channel_id,)).fetchone()
    con.close()
    return row


def ticket_set_claimer(channel_id: int, claimer_id: Optional[int]):
    con = db()
    con.execute("UPDATE tickets SET claimer_id=? WHERE channel_id=?", (claimer_id, channel_id))
    con.commit()
    con.close()


def ticket_close(channel_id: int, closed_by: int, closed_at: str):
    con = db()
    con.execute("UPDATE tickets SET closed_by=?, closed_at=? WHERE channel_id=?",
                (closed_by, closed_at, channel_id))
    con.commit()
    con.close()


def rating_insert(ticket_id: int, member_id: int, staff_id: int, stars: int, rated_at: str):
    con = db()
    con.execute("""
        INSERT INTO ratings(ticket_id, member_id, staff_id, stars, rated_at)
        VALUES(?,?,?,?,?)
    """, (ticket_id, member_id, staff_id, stars, rated_at))
    con.commit()
    con.close()


# =========================
# Helpers
# =========================
def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def fmt_dt(dt: datetime) -> str:
    # Example: Thursday, February 26, 2026 3:13 PM
    s = dt.astimezone(timezone.utc).strftime("%A, %B %d, %Y %I:%M %p")
    return s.replace(" 0", " ")


def duration_str(start: datetime, end: datetime) -> str:
    total = max(0, int((end - start).total_seconds()))
    mins = total // 60
    hrs = mins // 60
    mins = mins % 60
    return f"{hrs}h {mins}m" if hrs > 0 else f"{mins}m"


def safe_channel_name(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"[^a-z0-9\-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s[:90] if s else "ticket"


def mk_embed(title: str, desc: str = "", color: Optional[int] = None) -> discord.Embed:
    return discord.Embed(title=title, description=desc, color=(EMBED_COLOR if color is None else color))


def is_support(member: discord.Member) -> bool:
    return any(r.id == SUPPORT_ROLE_ID for r in member.roles)


def is_reason_bad(reason: str) -> bool:
    r = reason.strip().lower()
    bad_exact = {
        "hello", "hi", "hey", "test",
        "help", "i need help", "need help",
        "accept me admin", "accept admin", "give me admin",
        "admin", "support",
        "a", "asd", ".", "..", "..."
    }
    if r in bad_exact:
        return True
    if len(r) < 10:
        return True
    return False


async def try_timeout_3h(member: discord.Member):
    try:
        until = utc_now() + timedelta(hours=3)
        await member.edit(timed_out_until=until, reason="Meaningless ticket reason")
    except Exception:
        pass


# =========================
# Discord Setup
# =========================
intents = discord.Intents.default()
intents.guilds = True
intents.members = True  # needed for timeout
# message_content not needed here

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
GUILD_OBJ = discord.Object(id=GUILD_ID)


# =========================
# Voice 24/7
# =========================
async def ensure_voice_247(guild: discord.Guild):
    ch = guild.get_channel(VOICE_CHANNEL_ID)
    if not isinstance(ch, discord.VoiceChannel):
        return

    me = guild.me
    if me and me.voice and me.voice.channel and me.voice.channel.id == VOICE_CHANNEL_ID:
        return

    try:
        await ch.connect(reconnect=True, timeout=10)
    except Exception:
        pass


@client.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if client.user and member.id == client.user.id and after.channel is None:
        await ensure_voice_247(member.guild)


# =========================
# Panel text
# =========================
RULES_TEXT = (
    "هل انت متأكد من فتح التذكرة ؟\n"
    "**في حال الموافقة**\n\n"
    "• المحتوى الموجود داخل التذكرة يعتبر قابل للنشر، وإنما لا يسمح بنشره وتسجيل أي إدعاء،\n"
    "وإنما لا يسمح بعمل نسخة أو التقاط صورة للشاشة نهائياً بدون إذن الإدارة.\n\n"
    "• يحق للإدارة الإعتراض على أي كلام يتم أخذه منك أثناء استخدام التذكرة،\n"
    "وسوف لن يتم الرد عليك عند ذلك.\n\n"
    "• سيتم استخدام هذه المحادثة كمرجع في المستقبل في حال عدم التزامك أثناء التحدث مع الإدارة.\n\n"
    "**Please select a type to open a ticket.**"
)

REASON_NOTICE_EN = (
    "⚠️ **Important Notice**\n"
    "Please write the real and full reason for opening this ticket.\n\n"
    "Do NOT write things like:\n"
    "“hello” • “I need help” • “accept me admin” • or any meaningless text.\n\n"
    "Providing false or unclear information will result in a **3-hour timeout**."
)


# =========================
# Views / UI
# =========================
class GoToTicketView(discord.ui.View):
    def __init__(self, url: str):
        super().__init__(timeout=300)
        self.add_item(discord.ui.Button(label="Go To Ticket", url=url))


class TicketReasonModal(discord.ui.Modal, title="Ticket System"):
    def __init__(self, ticket_type: str):
        super().__init__(timeout=None)
        self.ticket_type = ticket_type
        self.reason = discord.ui.TextInput(
            label="Reason *",
            style=discord.TextStyle.paragraph,
            required=True,
            max_length=700,
            placeholder="Please provide all the details of the reason for opening the ticket."
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return

        member: discord.Member = interaction.user
        guild = interaction.guild

        reason_text = str(self.reason.value).strip()
        if is_reason_bad(reason_text):
            await try_timeout_3h(member)
            await interaction.response.send_message(
                "❌ Invalid reason. You have been timed out for **3 hours**.",
                ephemeral=True
            )
            return

        category = guild.get_channel(TICKET_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            await interaction.response.send_message("❌ Ticket category is invalid.", ephemeral=True)
            return

        # prevent multiple open tickets for same user
        existing = discord.utils.find(
            lambda c: isinstance(c, discord.TextChannel)
            and c.category_id == TICKET_CATEGORY_ID
            and (c.topic or "").find(f"Opener:{member.id}") != -1,
            guild.text_channels
        )
        if existing:
            await interaction.response.send_message(
                f"✅ You already have an open ticket: {existing.mention}",
                ephemeral=True
            )
            return

        ticket_id = next_ticket_id()
        opened_at_dt = utc_now()
        opened_at_str = opened_at_dt.isoformat()

        support_role = guild.get_role(SUPPORT_ROLE_ID)

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True
            ),
        }
        if support_role:
            overwrites[support_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True
            )

        title = "Support Ticket" if self.ticket_type == "support" else "Administrator Ticket"
        ch_name = safe_channel_name(f"ticket-{ticket_id}-{member.name}")
        channel = await guild.create_text_channel(
            name=ch_name,
            category=category,
            overwrites=overwrites,
            topic=f"TicketID:{ticket_id} | Opener:{member.id} | Type:{self.ticket_type}",
            reason="Ticket created"
        )

        ticket_insert(ticket_id, channel.id, member.id, self.ticket_type, reason_text, opened_at_str)

        # Success embed (with your success image) + Go To Ticket
        success = mk_embed("Ticket Created", "Your ticket has been created successfully.", color=0x2ECC71)
        success.set_image(url=SUCCESS_IMG)
        await interaction.response.send_message(
            embed=success,
            ephemeral=True,
            view=GoToTicketView(url=channel.jump_url)
        )

        # Inside ticket: wait embed (with wait image)
        wait_embed = mk_embed(
            f"Ticket Created - {title}",
            "Please wait for the staff to assist you.\nTo save time, please write the full reason for opening the ticket.",
            color=0xF39C12
        )
        wait_embed.set_image(url=WAIT_IMG)

        reason_embed = mk_embed("Ticket System – Reason", reason_text, color=0xF39C12)

        mention_support = support_role.mention if support_role else ""
        await channel.send(content=mention_support)
        await channel.send(embed=wait_embed)
        await channel.send(embed=reason_embed)
        await channel.send(view=TicketControlView())


class TicketTypeSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(
            placeholder="Please select a type to open a ticket.",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label="Support Ticket",
                    value="support",
                    description="Open a ticket for support.",
                    emoji="🎟️"
                ),
                discord.SelectOption(
                    label="Administrator Ticket",
                    value="admin",
                    description="Open a ticket to speak to an administrator.",
                    emoji="🛡️"
                ),
            ],
            custom_id="ticket:type_select"
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(REASON_NOTICE_EN, ephemeral=True)
        await interaction.followup.send_modal(TicketReasonModal(ticket_type=self.values[0]))


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())


class RatingView(discord.ui.View):
    def __init__(self, ticket_id: int, member_id: int, staff_id: int):
        super().__init__(timeout=600)
        self.ticket_id = ticket_id
        self.member_id = member_id
        self.staff_id = staff_id
        for stars in range(1, 6):
            self.add_item(RatingButton(stars))


class RatingButton(discord.ui.Button):
    def __init__(self, stars: int):
        super().__init__(label="⭐" * stars, style=discord.ButtonStyle.secondary, custom_id=f"ticket:rate:{stars}")
        self.stars = stars

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.view.member_id:
            await interaction.response.send_message("❌ This rating is not for you.", ephemeral=True)
            return

        rating_insert(self.view.ticket_id, self.view.member_id, self.view.staff_id, self.stars, utc_now().isoformat())

        guild = client.get_guild(GUILD_ID)
        if guild:
            ch = guild.get_channel(RATING_CHANNEL_ID)
            if isinstance(ch, discord.TextChannel):
                msg = mk_embed(
                    "⭐ Ticket Feedback",
                    f"👤 **Member:** <@{self.view.member_id}>\n"
                    f"🛠 **Handled By:** <@{self.view.staff_id}>\n"
                    f"⭐ **Rating:** {'⭐' * self.stars} ({self.stars}/5)"
                )
                await ch.send(embed=msg)

        await interaction.response.edit_message(
            embed=mk_embed("✅ Thanks!", f"Your rating: **{self.stars}/5** ⭐"),
            view=None
        )


class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.success, emoji="✅", custom_id="ticket:claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return
        if not is_support(interaction.user):
            await interaction.response.send_message("❌ Only support can claim.", ephemeral=True)
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return

        t = ticket_get_by_channel(interaction.channel.id)
        if not t:
            await interaction.response.send_message("❌ This is not a ticket channel.", ephemeral=True)
            return

        ticket_set_claimer(interaction.channel.id, interaction.user.id)
        claimed = mk_embed("Ticket System", f"The ticket has been claimed by {interaction.user.mention}.", color=0x2ECC71)
        await interaction.response.send_message(embed=claimed)

    @discord.ui.button(label="Unclaim", style=discord.ButtonStyle.secondary, emoji="↩️", custom_id="ticket:unclaim")
    async def unclaim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return
        if not is_support(interaction.user):
            await interaction.response.send_message("❌ Only support can unclaim.", ephemeral=True)
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return

        t = ticket_get_by_channel(interaction.channel.id)
        if not t:
            await interaction.response.send_message("❌ This is not a ticket channel.", ephemeral=True)
            return

        ticket_set_claimer(interaction.channel.id, None)
        await interaction.response.send_message(
            embed=mk_embed("Ticket System", f"The ticket has been unclaimed by {interaction.user.mention}.", color=0x95A5A6)
        )

    @discord.ui.button(label="Options", style=discord.ButtonStyle.primary, emoji="⚙️", custom_id="ticket:options")
    async def options(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⚙️ Options are not enabled yet.", ephemeral=True)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, emoji="🔒", custom_id="ticket:close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("❌ Error.", ephemeral=True)
            return

        t = ticket_get_by_channel(interaction.channel.id)
        if not t:
            await interaction.response.send_message("❌ This is not a ticket channel.", ephemeral=True)
            return

        ticket_id, channel_id, opener_id, ttype, reason, opened_at, claimer_id, closed_by, closed_at = t

        # opener or support can close
        if interaction.user.id != opener_id and not is_support(interaction.user):
            await interaction.response.send_message("❌ You don't have permission to close this ticket.", ephemeral=True)
            return

        closed_at_dt = utc_now()
        ticket_close(interaction.channel.id, interaction.user.id, closed_at_dt.isoformat())

        opened_at_dt = datetime.fromisoformat(opened_at)
        dur = duration_str(opened_at_dt, closed_at_dt)

        opener_mention = f"<@{opener_id}>"
        claimed_mention = f"<@{claimer_id}>" if claimer_id else "None"
        closer_mention = interaction.user.mention

        dm_embed = mk_embed("Your ticket has been closed.", "")
        dm_embed.add_field(name="Opened By:", value=opener_mention, inline=False)
        dm_embed.add_field(name="Claimed By:", value=claimed_mention, inline=False)
        dm_embed.add_field(name="Reason:", value=reason if reason else "No reason", inline=False)
        dm_embed.add_field(name="Closed By:", value=closer_mention, inline=False)
        dm_embed.add_field(name="Opened At:", value=fmt_dt(opened_at_dt), inline=False)
        dm_embed.add_field(name="Closed At:", value=fmt_dt(closed_at_dt), inline=False)
        dm_embed.add_field(name="Ticket Duration:", value=dur, inline=False)
        dm_embed.add_field(name="Ticket ID:", value=str(ticket_id), inline=False)
        dm_embed.set_footer(text="Thank you for contacting us 💜")

        staff_for_rating = claimer_id if claimer_id else interaction.user.id

        opener_member = interaction.guild.get_member(opener_id)
        if opener_member:
            try:
                await opener_member.send(embed=dm_embed)
                await opener_member.send(
                    embed=mk_embed("We value your feedback", "Please rate your experience:"),
                    view=RatingView(ticket_id, opener_id, staff_for_rating)
                )
            except Exception:
                pass

        await interaction.response.send_message(
            embed=mk_embed("Ticket System", f"The ticket has been closed by {interaction.user.mention}.", color=0x2ECC71)
        )

        try:
            await interaction.channel.delete(reason=f"Ticket closed (ID {ticket_id})")
        except Exception:
            pass


# =========================
# Commands / Events
# =========================
@client.event
async def on_ready():
    db_init()

    # persistent views (important after restart)
    client.add_view(TicketPanelView())
    client.add_view(TicketControlView())

    try:
        await tree.sync(guild=GUILD_OBJ)
    except Exception:
        pass

    guild = client.get_guild(GUILD_ID)
    if guild:
        await ensure_voice_247(guild)

    print(f"Logged in as {client.user} | Guild: {GUILD_ID}")


@tree.command(name="ticketpanel", description="Send the ticket panel in the panel channel.", guild=GUILD_OBJ)
async def ticketpanel(interaction: discord.Interaction):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("❌ Error.", ephemeral=True)
        return

    # only support can send panel
    if not is_support(interaction.user):
        await interaction.response.send_message("❌ Only support can use this.", ephemeral=True)
        return

    panel_ch = interaction.guild.get_channel(TICKET_PANEL_CHANNEL_ID)
    if not isinstance(panel_ch, discord.TextChannel):
        await interaction.response.send_message("❌ Ticket panel channel is invalid.", ephemeral=True)
        return

    e = mk_embed("Ticket System", RULES_TEXT)
    await panel_ch.send(embed=e, view=TicketPanelView())
    await interaction.response.send_message("✅ Ticket panel sent.", ephemeral=True)


# =========================
# Run
# =========================
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("Missing env var DISCORD_TOKEN")

client.run(TOKEN)