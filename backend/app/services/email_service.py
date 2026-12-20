"""
Unified Email Service for Wolf Goat Pig Application

Handles all email functionality using a provider-based strategy (SMTP or Gmail OAuth2).
"""

import html
import logging
import os
import re
from abc import ABC, abstractmethod
from typing import Any

import emails
from jinja2 import Template

# Import email providers
from .providers.gmail_oauth2_provider import create_gmail_oauth2_provider
from .providers.resend_provider import create_resend_provider

logger = logging.getLogger(__name__)

# --- Provider Abstract Base Class ---


class EmailProvider(ABC):
    """Abstract base class for an email provider."""

    @abstractmethod
    def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str | None = None,
    ) -> bool:
        pass

    @abstractmethod
    def is_configured(self) -> bool:
        pass

    def get_configuration_status(self) -> dict[str, Any]:
        return {"provider": self.__class__.__name__, "configured": self.is_configured()}


# --- SMTP Provider Implementation ---


class SMTPEmailProvider(EmailProvider):
    """Email provider for sending emails via SMTP."""

    def __init__(self):
        self.smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com")
        self.smtp_port = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user = os.getenv("SMTP_USER", "")
        self.smtp_password = os.getenv("SMTP_PASSWORD", "")
        self.from_email = os.getenv("FROM_EMAIL", self.smtp_user)
        self.from_name = os.getenv("FROM_NAME", "Wolf Goat Pig")

    def is_configured(self) -> bool:
        return bool(self.smtp_user and self.smtp_password and self.smtp_host)

    def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str | None = None,
    ) -> bool:
        if not self.is_configured():
            logger.error("SMTP provider is not configured. Cannot send email.")
            return False
        try:
            message = emails.html(
                html=html_body,
                text=text_body or self._html_to_text(html_body),
                subject=subject,
                mail_from=(self.from_name, self.from_email),
            )
            response = message.send(
                to=to_email,
                smtp={
                    "host": self.smtp_host,
                    "port": self.smtp_port,
                    "tls": True,
                    "user": self.smtp_user,
                    "password": self.smtp_password,
                },
            )
            if response.status_code in [250, 251, 252]:
                logger.info(f"Email sent successfully to {to_email} via SMTP.")
                return True
            logger.error(f"Failed to send email to {to_email} via SMTP. Status: {response.status_code}")
            return False
        except Exception as e:
            logger.error(f"Error sending email via SMTP to {to_email}: {e}")
            return False

    def _html_to_text(self, html: str) -> str:
        text = re.sub("<[^<]+?>", "", html)
        text = re.sub(r"\s+", " ", text).strip()
        return text


# --- Unified Email Service ---


class RoundEmailRejectedError(Exception):
    """Transport evidence proves rejection before acceptance; safe bounded retry.

    Legacy Boolean False is NOT this evidence and must remain uncertain.
    """


class EmailService:
    """A unified service for sending emails using a configured provider."""

    def __init__(self):
        self.provider: EmailProvider | None = self._get_configured_provider()
        if not self.provider:
            logger.warning("No email provider is configured. Email functionality will be disabled.")

    def _get_configured_provider(self) -> EmailProvider | None:
        """Determines which email provider to use based on environment variables."""
        email_provider_type = os.getenv("EMAIL_PROVIDER", "smtp").lower()

        if email_provider_type == "gmail_oauth2":
            logger.info("Using Gmail OAuth2 email provider.")
            gmail_provider = create_gmail_oauth2_provider()
            return gmail_provider  # type: ignore

        if email_provider_type == "resend":
            logger.info("Using Resend email provider.")
            resend_provider = create_resend_provider()
            return resend_provider  # type: ignore

        logger.info("Using SMTP email provider.")
        return SMTPEmailProvider()

    def is_configured(self) -> bool:
        return self.provider is not None and self.provider.is_configured()

    def _send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str | None = None,
    ) -> bool:
        if not self.is_configured():
            logger.error("Email service is not configured. Cannot send email.")
            return False
        if self.provider is not None:
            return self.provider.send_email(to_email, subject, html_body, text_body)
        return False

    def send_round_conflict_notification(self, *, to_email: str, issue_id: str, path: str) -> bool:
        """Provider acceptance only; False cannot establish safe resend."""
        from html import escape

        from .round_delivery import safe_round_path

        if not safe_round_path(path):
            raise ValueError("Round notification requires a safe application path")
        base = os.getenv("FRONTEND_URL", "https://seventh-country-232522.web.app").rstrip("/")
        url = base + path
        subject = "A Wolf Goat Pig round needs review"
        content = f'<p>A round needs review.</p><p><a href="{escape(url, quote=True)}">Review round</a></p>'
        html = Template(self._get_base_template()).render(subject=subject, content=content)
        return self._send_email(to_email, subject, html, f"A round needs review.\n{url}\nIssue: {issue_id}")

    def send_test_email(self, to_email: str, admin_name: str = "Admin") -> bool:
        """Sends a test email to verify the current provider's configuration."""
        provider_name = self.provider.__class__.__name__ if self.provider else "None"
        subject = f"Wolf Goat Pig - Test Email ({provider_name})"

        html_body = f"""
        <html><body>
            <h2>Wolf Goat Pig Email Test</h2>
            <p>Hello {admin_name},</p>
            <p>This is a test email from your Wolf Goat Pig application to verify that the <strong>{provider_name}</strong> is working correctly.</p>
            <p>If you received this, your configuration is correct!</p>
        </body></html>
        """
        text_body = f"Wolf Goat Pig Email Test\nHello {admin_name},\nThis is a test email to verify that the {provider_name} is working."

        return self._send_email(to_email, subject, html_body, text_body)

    def _preferences_url(self) -> str:
        """Account page, where each player controls their own email preferences."""
        return f"{os.getenv('FRONTEND_URL', 'https://seventh-country-232522.web.app').rstrip('/')}/account"

    def _get_base_template(self) -> str:
        """Returns the base HTML email template. Every email gets the preferences link."""
        return (
            """
        <!DOCTYPE html>
        <html>
        <head>
            <title>{{ subject }}</title>
        </head>
        <body>
            <div class="container">
                <div class="header"><h1>Wolf Goat Pig</h1></div>
                <div class="content">{{ content }}</div>
                <div class="footer">
                    <p>Wing Point Golf & Country Club</p>
                    <p style="color: #6b7280; font-size: 12px;">
                        <a href="PREFERENCES_URL">Manage your email preferences</a>
                    </p>
                </div>
            </div>
        </body>
        </html>
        """
        ).replace("PREFERENCES_URL", self._preferences_url())

    def _intro_html(self, intro: str | None) -> str:
        """The AI Commissioner paragraph (escaped), or nothing when there isn't one."""
        if not intro:
            return ""
        return f'<p style="font-style: italic;">{html.escape(intro)}</p>'

    def send_sunday_reminder(
        self, to_email: str, player_name: str, game_date: str, signed_up: list[str], intro: str | None = None
    ) -> bool:
        """Thursday nudge for Sunday's game (see services/sunday_reminder.py)."""
        from datetime import datetime

        try:
            day = datetime.strptime(game_date, "%Y-%m-%d").strftime("%A, %B %-d")
        except ValueError:
            day = game_date
        signup_url = f"{os.getenv('FRONTEND_URL', 'https://seventh-country-232522.web.app').rstrip('/')}/signup"
        count = len(signed_up)

        if count:
            subject = f"⛳ Sunday's game: {count} signed up so far"
            who_html = f"<p>In so far: {html.escape(', '.join(signed_up))}</p>"
            who_text = f"In so far: {', '.join(signed_up)}"
        else:
            subject = "⛳ Sunday's game: be the first to sign up"
            who_html = "<p>Nobody's signed up yet &mdash; get your name on the sheet.</p>"
            who_text = "Nobody's signed up yet - get your name on the sheet."

        content = f"""
        <h2>&#9971; {day}</h2>
        <p>Hi {html.escape(player_name)},</p>
        {self._intro_html(intro)}
        <p>Sunday's Wolf Goat Pig game is coming together. <strong>{count}</strong> signed up so far.</p>
        {who_html}
        <p style="margin: 24px 0;">
            <a href="{signup_url}"
               style="background: #047857; color: #fff; padding: 12px 24px; border-radius: 8px;
                      text-decoration: none; font-weight: 600; display: inline-block;">
                Sign up to play
            </a>
        </p>
        """
        html_body = Template(self._get_base_template()).render(subject=subject, content=content)
        intro_text = f"{intro}\n\n" if intro else ""
        text_body = (
            f"{day}\n\nHi {player_name},\n\n{intro_text}"
            f"Sunday's Wolf Goat Pig game is coming together. {count} signed up so far.\n"
            f"{who_text}\n\nSign up to play: {signup_url}\n\n"
            f"Manage your email preferences: {self._preferences_url()}\n"
        )
        return self._send_email(to_email=to_email, subject=subject, html_body=html_body, text_body=text_body)

    def send_weekly_highlights(self, to_email: str, player_name: str, highlights: dict[str, Any]) -> bool:
        """League-wide highlights for the week that just ended (see services/weekly_highlights.py)."""

        def q(value: float) -> str:
            return f"{value:+g} quarters"

        def esc(value: Any) -> str:
            return html.escape(str(value))

        lines = []
        if br := highlights.get("biggest_round"):
            lines.append(f"Biggest round: {esc(br['player'])}, {q(br['quarters'])} at {esc(br['course'])}")
        if te := highlights.get("top_earner"):
            lines.append(
                f"Top earner of the week: {esc(te['player'])}, {q(te['quarters'])} over {te['rounds']} round(s)"
            )
        if bh := highlights.get("biggest_hole"):
            lines.append(
                f"Biggest hole: {esc(bh['player'])} took {q(bh['quarters'])} on #{esc(bh['hole'])} at {esc(bh['course'])}"
            )
        if im := highlights.get("ironman"):
            lines.append(f"Ironman: {esc(', '.join(im['players']))}, {im['rounds']} rounds")

        rounds = highlights["rounds"]
        intro = (
            f"{rounds} round{'s' if rounds != 1 else ''} at {esc(', '.join(highlights['courses']))} "
            f"with {len(highlights['players'])} players."
        )
        items = "".join(f"<li>{line}</li>" for line in lines)
        site = os.getenv("FRONTEND_URL", "https://seventh-country-232522.web.app").rstrip("/")
        stories = highlights.get("stories") or []
        stories_html = (
            "<h3>From the round stories</h3>"
            + "".join(
                f'<blockquote style="margin: 0 0 12px; padding-left: 12px; border-left: 3px solid #d1d5db;">'
                f"&ldquo;{esc(s['body'])}&rdquo;<br>"
                f'<span style="color: #6b7280; font-size: 13px;">{esc(s["author"])}, '
                f'<a href="{esc(site + s["path"])}">{esc(s["where"])}</a></span></blockquote>'
                for s in stories
            )
            if stories
            else ""
        )
        stories_text = (
            "From the round stories:\n"
            + "".join(f'- "{s["body"]}" ({s["author"]}, {s["where"]}) {site}{s["path"]}\n' for s in stories)
            + "\n"
            if stories
            else ""
        )
        commentary = highlights.get("commissioner_commentary") or []
        commentary_html = (
            "<h3>From the Commissioner</h3>"
            + "".join(
                f"<p>{esc(item['text'])}<br>"
                f'<span style="color: #6b7280; font-size: 13px;">— {esc(item["author"])}</span></p>'
                for item in commentary
            )
            if commentary
            else ""
        )
        commentary_text = (
            "From the Commissioner:\n" + "".join(f"{item['text']}\n— {item['author']}\n" for item in commentary) + "\n"
            if commentary
            else ""
        )
        content = f"""
        <h2>&#9971; This week in Wolf Goat Pig</h2>
        <p>Hi {esc(player_name)},</p>
        {self._intro_html(highlights.get("intro"))}{commentary_html}
        <p>{intro}</p>
        <ul>{items}</ul>
        {stories_html}
        <p style="color: #6b7280; font-size: 13px;">Played: {esc(", ".join(highlights["players"]))}</p>
        """
        html_body = Template(self._get_base_template()).render(subject="This week in Wolf Goat Pig", content=content)
        text_body = (
            f"This week in Wolf Goat Pig\n\nHi {player_name},\n\n"
            + (f"{highlights['intro']}\n\n" if highlights.get("intro") else "")
            + commentary_text
            + f"{html.unescape(intro)}\n\n"
            + "".join(f"- {html.unescape(line)}\n" for line in lines)
            + (f"\n{stories_text}" if stories_text else "")
            + f"\nPlayed: {', '.join(highlights['players'])}\n\n"
            f"Manage your email preferences: {self._preferences_url()}\n"
        )
        return self._send_email(
            to_email=to_email,
            subject="⛳ This week in Wolf Goat Pig",
            html_body=html_body,
            text_body=text_body,
        )

    def send_recap_commentary_prompt(self, to_email: str, player_name: str, week_start: str) -> bool:
        """Sunday note asking a commissioner to add commentary before Monday's recap."""
        site = os.getenv("FRONTEND_URL", "https://seventh-country-232522.web.app").rstrip("/")
        link = f"{site}/commissioner/recap/{week_start}"
        subject = "Add commentary before Monday's recap"
        content = f"""
        <p>Hi {html.escape(player_name)},</p>
        <p>Monday's weekly recap is coming up. Add a short note if you want it included.</p>
        <p style="margin: 24px 0;">
            <a href="{html.escape(link, quote=True)}"
               style="background: #047857; color: #fff; padding: 12px 24px; border-radius: 8px;
                      text-decoration: none; font-weight: 600; display: inline-block;">
                Add commentary
            </a>
        </p>
        """
        html_body = Template(self._get_base_template()).render(subject=subject, content=content)
        text_body = (
            f"Hi {player_name},\n\n"
            "Monday's weekly recap is coming up. Add a short note if you want it included.\n\n"
            f"Add commentary: {link}\n\n"
            f"Manage your email preferences: {self._preferences_url()}\n"
        )
        return self._send_email(to_email=to_email, subject=subject, html_body=html_body, text_body=text_body)

    def send_signup_confirmation(self, to_email: str, player_name: str, signup_date: str) -> bool:
        """Sends a signup confirmation email."""
        content = f"""
        <h2>Signup Confirmed!</h2>
        <p>Hi {player_name},</p>
        <p>You're all set for Wolf Goat Pig on <strong>{signup_date}</strong>.</p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Golf Signup Confirmed", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"You're signed up for Wolf Goat Pig - {signup_date}",
            html_body=html_body,
        )

    def send_same_day_signup_notification(
        self, *, to_email: str, player_name: str, joining_player_name: str, signup_date: str, signed_up_count: int
    ) -> bool:
        """Tell an opted-in player who just joined a day they are playing."""
        headcount = f"There are now {signed_up_count} player{'' if signed_up_count == 1 else 's'} signed up."
        subject = f"Someone joined your golf day - {signup_date}"
        content = (
            f"<h2>Someone joins your day</h2><p>Hi {html.escape(player_name)},</p>"
            f"<p><strong>{html.escape(joining_player_name)}</strong> just signed up for "
            f"Wolf Goat Pig on <strong>{html.escape(signup_date)}</strong>, "
            f"a day you're already signed up for.</p><p>{headcount}</p>"
        )
        html_body = Template(self._get_base_template()).render(subject=subject, content=content)
        text_body = (
            f"Hi {player_name},\n\n{joining_player_name} just signed up for Wolf Goat Pig "
            f"on {signup_date}, a day you're already signed up for.\n\n{headcount}\n\n"
            f"Manage your email preferences: {self._preferences_url()}\n"
        )
        return self._send_email(to_email, subject, html_body, text_body)

    def send_welcome_email(self, to_email: str, player_name: str) -> bool:
        """Sends a welcome email when a new account is auto-created on first login.

        A one-time "welcome to WGP, here's how it works" transactional email,
        styled like send_signup_confirmation (HTML + plaintext via the base
        template). Matches the existing convention: the method just builds and
        sends — no per-method opt-out gate (preferences are seeded with sane
        defaults at account creation and managed via /me/email-preferences).
        """
        frontend_base = os.getenv("FRONTEND_URL", "https://seventh-country-232522.web.app").rstrip("/")
        account_url = f"{frontend_base}/account#club-player"
        content = f"""
        <h2>Welcome to Wolf Goat Pig!</h2>
        <p>Hi {player_name},</p>
        <p>Glad to have you in the group. Wolf Goat Pig is a Sunday tradition out
        here, and your spot at the table is now official &mdash; no more chasing
        the tee sheet or squinting at a spreadsheet to see where you stand.</p>
        <p>Here's the short version of how it works:</p>
        <ul>
            <li><strong>Link your club player</strong> &mdash; optional. It attaches older tee-sheet rounds. You can sign up with your profile name either way.</li>
            <li><strong>Sign up for a play date</strong> &mdash; you'll land right on the tee sheet, same as always.</li>
            <li><strong>We'll match &amp; pair you</strong>, and email you the moment your group comes together.</li>
            <li><strong>Scores, standings, and your running tally</strong> all live in the app.</li>
        </ul>
        <p>You can <a href="{account_url}">link your club player in Account</a> whenever
        you want older rounds attached. New players can sign up immediately with
        the name on their profile.</p>
        <p>Welcome aboard &mdash; see you on the first tee. &#9971;</p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Welcome to Wolf Goat Pig", content=content)

        text_body = (
            f"Welcome to Wolf Goat Pig!\n\n"
            f"Hi {player_name},\n\n"
            "Glad to have you in the group. Wolf Goat Pig is a Sunday tradition out "
            "here, and your spot at the table is now official - no more chasing the "
            "tee sheet or squinting at a spreadsheet to see where you stand.\n\n"
            "Here's the short version of how it works:\n"
            "- Link your club player - optional. It attaches older tee-sheet rounds. You can sign up with your profile name either way.\n"
            "- Sign up for a play date - you'll land right on the tee sheet, same as always.\n"
            "- We'll match & pair you, and email you the moment your group comes together.\n"
            "- Scores, standings, and your running tally all live in the app.\n\n"
            f"Link your club player in Account whenever you want older rounds attached: {account_url}\n"
            "New players can sign up immediately with the name on their profile.\n\n"
            "Welcome aboard - see you on the first tee!"
        )

        return self._send_email(
            to_email=to_email,
            subject="Welcome to Wolf Goat Pig",
            html_body=html_body,
            text_body=text_body,
        )

    def send_attestation_request(
        self,
        to_email: str,
        attester_name: str,
        poster_name: str,
        round_date: str,
        score: int,
    ) -> bool:
        """Ask a foursome member to attest a round another member just posted.

        Modeled on send_welcome_email: builds and sends a transactional email
        (HTML + plaintext via the base template), no per-method opt-out gate.
        The poster's round becomes authoritative only once a foursome member
        attests it in the app.
        """
        quarters = f"+{score}" if score > 0 else str(score)
        content = f"""
        <h2>Confirm a Wolf Goat Pig round</h2>
        <p>Hi {attester_name},</p>
        <p><strong>{poster_name}</strong> posted a round for <strong>{round_date}</strong>
        and listed you in the foursome.</p>
        <p>Reported result: <strong>{quarters} quarters</strong>.</p>
        <p>Open the app to confirm it. The round won't count toward standings
        until a foursome member attests it.</p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Confirm a Wolf Goat Pig round", content=content)

        text_body = (
            "Confirm a Wolf Goat Pig round\n\n"
            f"Hi {attester_name},\n\n"
            f"{poster_name} posted a round for {round_date} and listed you in the foursome.\n"
            f"Reported result: {quarters} quarters.\n\n"
            "Open the app to confirm it. The round won't count toward standings "
            "until a foursome member attests it.\n"
        )

        return self._send_email(
            to_email=to_email,
            subject=f"Confirm {poster_name}'s Wolf Goat Pig round ({round_date})",
            html_body=html_body,
            text_body=text_body,
        )

    def send_new_player_notification(
        self,
        to_email: str,
        new_player_name: str,
        new_player_email: str | None = None,
    ) -> bool:
        """Alert an admin that a new golfer signed up with no canonical match.

        The player can use the app, but their signups will not sync to the
        legacy tee sheet until they are added to the dropdown on Jeff's system
        and then promoted in the admin roster view.
        """
        email_line = f"<p>Email: <strong>{new_player_email}</strong></p>" if new_player_email else ""
        content = f"""
        <h2>New player needs onboarding</h2>
        <p><strong>{new_player_name}</strong> just signed up for Wolf Goat Pig but isn't
        on the legacy tee-sheet roster yet.</p>
        {email_line}
        <p>To enable their sign-ups to sync to the tee sheet:</p>
        <ol>
            <li>Add <strong>{new_player_name}</strong> to the dropdown on the
            thousand-cranes.com tee sheet.</li>
            <li>Promote them in the app's pending-players admin view.</li>
        </ol>
        <p>Until then they can play, but their date sign-ups won't reach the legacy board.</p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="New WGP player needs onboarding", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"New WGP player needs onboarding: {new_player_name}",
            html_body=html_body,
        )

    def send_account_claim_notification(
        self,
        to_email: str,
        canonical_name: str,
        requester_email: str | None = None,
    ) -> bool:
        """Alert an admin that a returning player asked to be connected to their original profile."""
        who = f"<strong>{html.escape(requester_email)}</strong>" if requester_email else "A player"
        safe_name = html.escape(canonical_name)
        content = f"""
        <h2>Player wants their history connected</h2>
        <p>{who} signed in and says they are <strong>{safe_name}</strong>.
        That player's original profile has no login yet.</p>
        <p>Open the admin page → <strong>Account links</strong> → <strong>Claim requests</strong>
        to approve or dismiss it.</p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="WGP claim request", content=content)
        return self._send_email(
            to_email=to_email,
            subject=f"WGP claim request: {canonical_name}",
            html_body=html_body,
        )

    def send_pairing_notification(
        self,
        to_email: str,
        player_name: str,
        game_date: str,
        teams: list,
        player_team_number: int | None = None,
    ) -> bool:
        """Sends the RNG pairing results to a player.

        Args:
            to_email: Player's email address
            player_name: Player's display name
            game_date: The game date (YYYY-MM-DD)
            teams: List of team dicts with players
            player_team_number: Which team this player is on (1-indexed), None if alternate
        """
        from datetime import datetime

        # Format the date nicely
        try:
            date_obj = datetime.strptime(game_date, "%Y-%m-%d")
            formatted_date = date_obj.strftime("%A, %B %d, %Y")
        except ValueError:
            formatted_date = game_date

        # Build team HTML
        teams_html = ""
        for i, team in enumerate(teams, 1):
            team_players = team.get("players", [])
            player_names = [p.get("player_name", "Unknown") for p in team_players]
            is_player_team = i == player_team_number

            team_style = "background: #e8f5e9; border: 2px solid #28a745;" if is_player_team else "background: #f8f9fa;"
            team_label = " (Your Team!)" if is_player_team else ""

            teams_html += f"""
            <div style="margin: 10px 0; padding: 15px; border-radius: 8px; {team_style}">
                <strong style="color: #333;">Group {i}{team_label}</strong>
                <ul style="margin: 10px 0 0 0; padding-left: 20px;">
                    {"".join(f'<li style="margin: 5px 0;">{name}</li>' for name in player_names)}
                </ul>
            </div>
            """

        # Personalized message
        if player_team_number:
            assignment_msg = f"<p style='font-size: 18px; color: #28a745;'><strong>You're in Group {player_team_number}!</strong></p>"
        else:
            assignment_msg = "<p style='color: #856404;'><strong>You're listed as an alternate.</strong> You'll play if someone can't make it.</p>"

        content = f"""
        <h2>🎲 Sunday Pairings Are In!</h2>
        <p>Hi {player_name},</p>
        <p>The RNG calculator has spoken! Here are your pairings for <strong>{formatted_date}</strong>:</p>

        {assignment_msg}

        <h3 style="margin-top: 25px;">All Groups:</h3>
        {teams_html}

        <p style="margin-top: 20px; padding: 15px; background: #e3f2fd; border-radius: 6px;">
            See you on the course! 🏌️
        </p>
        """

        template = Template(self._get_base_template())
        html_body = template.render(subject="Sunday Pairings", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"🎲 Your Sunday Golf Pairings - {formatted_date}",
            html_body=html_body,
        )

    def send_callout_notification(
        self,
        to_email: str,
        player_name: str,
        game_date: str,
        signup_count: int,
        needed: int,
        intro: str | None = None,
    ) -> bool:
        """Calls an opt-in player to fill out a short game.

        Sent when signups for a date fall short of a full foursome and the
        player has opted into the callout list. Includes a direct sign-up link.

        Args:
            to_email: Player's email address
            player_name: Player's display name
            game_date: The game date (YYYY-MM-DD)
            signup_count: How many players are currently signed up
            needed: How many more players are needed to complete the foursome(s)
        """
        from datetime import datetime

        try:
            date_obj = datetime.strptime(game_date, "%Y-%m-%d")
            formatted_date = date_obj.strftime("%A, %B %d, %Y")
        except ValueError:
            formatted_date = game_date

        app_base_url = os.getenv("APP_BASE_URL", "https://seventh-country-232522.web.app").rstrip("/")
        signup_url = f"{app_base_url}/signup"

        player_word = "player" if needed == 1 else "players"
        content = f"""
        <h2>⛳ We need {needed} more {player_word} for {formatted_date}!</h2>
        <p>Hi {player_name},</p>
        {self._intro_html(intro)}
        <p>There {"is" if signup_count == 1 else "are"} <strong>{signup_count}</strong>
        signed up so far &mdash; we're <strong>{needed} short</strong> of a full group.
        You're on the callout list, so you're getting first dibs.</p>
        <p style="margin: 24px 0;">
            <a href="{signup_url}"
               style="background: #047857; color: #fff; padding: 12px 24px; border-radius: 8px;
                      text-decoration: none; font-weight: 600; display: inline-block;">
                Sign up to play
            </a>
        </p>
        <p style="color: #6b7280; font-size: 13px;">
            Already in? Ignore this &mdash; you may be getting it before your signup synced.
            Don't want these? Turn off the callout list in your email settings.
        </p>
        """

        template = Template(self._get_base_template())
        html_body = template.render(subject="We're short for a game", content=content)

        text_body = (
            f"We need {needed} more {player_word} for {formatted_date}!\n\n"
            f"Hi {player_name},\n\n"
            + (f"{intro}\n\n" if intro else "")
            + f"There are {signup_count} signed up so far - we're {needed} short of a full group. "
            "You're on the callout list, so you're getting first dibs.\n\n"
            f"Sign up to play: {signup_url}\n\n"
            "Don't want these? Turn off the callout list in your email settings."
        )

        return self._send_email(
            to_email=to_email,
            subject=f"⛳ {needed} more needed for {formatted_date}",
            html_body=html_body,
            text_body=text_body,
        )

    def send_tee_time_request(
        self,
        to_email: str,
        game_date: str,
        teams: list,
        player_count: int,
        remaining_players: int = 0,
    ) -> bool:
        """Sends a tee time reservation request to the golf course.

        Args:
            to_email: Golf course email address
            game_date: The game date (YYYY-MM-DD)
            teams: List of team dicts with players
            player_count: Total number of players
            remaining_players: Number of alternates not in a full group
        """
        from datetime import datetime

        # Format the date nicely
        try:
            date_obj = datetime.strptime(game_date, "%Y-%m-%d")
            formatted_date = date_obj.strftime("%A, %B %d, %Y")
            day_of_week = date_obj.strftime("%A")
        except ValueError:
            formatted_date = game_date
            day_of_week = "Sunday"

        # Build team/group HTML
        groups_html = ""
        for i, team in enumerate(teams, 1):
            team_players = team.get("players", [])
            player_names = [p.get("player_name", "Unknown") for p in team_players]

            groups_html += f"""
            <div style="margin: 15px 0; padding: 15px; background: #f8f9fa; border-radius: 8px; border-left: 4px solid #28a745;">
                <strong style="color: #333;">Group {i} ({len(player_names)} players)</strong>
                <ul style="margin: 10px 0 0 0; padding-left: 20px;">
                    {"".join(f'<li style="margin: 5px 0;">{name}</li>' for name in player_names)}
                </ul>
            </div>
            """

        # Summary info
        alternates_note = ""
        if remaining_players > 0:
            alternates_note = (
                f"<p style='color: #856404;'><em>Plus {remaining_players} alternate(s) if space allows.</em></p>"
            )

        content = f"""
        <h2>Tee Time Request - {day_of_week} Wolf Goat Pig</h2>

        <p>Hi Dominic,</p>

        <p>We have <strong>{player_count} players</strong> signed up for Wolf Goat Pig on <strong>{formatted_date}</strong>.</p>

        <p>Could you please reserve <strong>{len(teams)} tee time(s)</strong> for us? Here are the groups:</p>

        {groups_html}

        {alternates_note}

        <p style="margin-top: 25px; padding: 15px; background: #e3f2fd; border-radius: 6px;">
            <strong>Preferred time:</strong> Afternoon (we're flexible on exact times)<br>
            <strong>Course:</strong> Wing Point Golf & Country Club
        </p>

        <p style="margin-top: 20px;">Thanks!</p>
        <p><em>- Wolf Goat Pig Automated System</em></p>
        """

        template = Template(self._get_base_template())
        html_body = template.render(subject="Tee Time Request", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"Tee Time Request: {len(teams)} groups for {formatted_date}",
            html_body=html_body,
        )

    # ========================================================================
    # Match / Availability Flow Emails
    # ========================================================================

    def send_match_found(
        self,
        to_email: str,
        player_name: str,
        match_day: str,
        overlap_start: str,
        overlap_end: str,
        suggested_tee_time: str,
        group_players: list[str],
        match_id: int,
        app_url: str = "",
    ) -> bool:
        """Sends an email when a new match group is found.

        Args:
            to_email: Recipient email
            player_name: Recipient's display name
            match_day: Day name (e.g. "Saturday")
            overlap_start: Start of availability overlap (e.g. "9:00 AM")
            overlap_end: End of availability overlap (e.g. "1:00 PM")
            suggested_tee_time: Suggested tee time (e.g. "9:00 AM")
            group_players: List of all player names in the group
            match_id: Database ID for the match suggestion
            app_url: Base URL of the app for deep links
        """
        other_players = [n for n in group_players if n != player_name]
        others_str = (
            ", ".join(other_players[:-1]) + f" and {other_players[-1]}"
            if len(other_players) > 1
            else other_players[0]
            if other_players
            else ""
        )

        match_url = f"{app_url}/signup?tab=my-matches" if app_url else ""
        cta_html = (
            f'<a href="{match_url}" style="display:inline-block;padding:12px 24px;background:#047857;color:#fff;border-radius:8px;text-decoration:none;font-weight:600;margin-top:10px;">View Match &amp; Respond</a>'
            if match_url
            else ""
        )

        players_html = "".join(f'<li style="margin:5px 0;font-size:15px;">{name}</li>' for name in group_players)

        content = f"""
        <h2>⛳ Golf Match Found!</h2>
        <p>Hi {player_name},</p>
        <p>Great news — we found a group that works for <strong>{match_day}</strong>! You've been matched with {others_str}.</p>

        <div style="margin:20px 0;padding:20px;background:#f0fdf4;border-radius:10px;border:1px solid #bbf7d0;">
            <div style="margin-bottom:12px;">
                <strong style="font-size:16px;color:#047857;">📅 {match_day}</strong>
            </div>
            <div style="margin-bottom:8px;color:#4b5563;">
                ⏰ <strong>Available window:</strong> {overlap_start} – {overlap_end}
            </div>
            <div style="margin-bottom:16px;color:#4b5563;">
                🎯 <strong>Suggested tee time:</strong> {suggested_tee_time}
            </div>
            <div>
                <strong style="color:#374151;">🏌️ Your group:</strong>
                <ul style="margin:8px 0 0 0;padding-left:20px;">
                    {players_html}
                </ul>
            </div>
        </div>

        <p>Everyone in this group is available during this window. Accept the match in the app and once everyone confirms, you'll be able to book a tee time together.</p>

        <div style="text-align:center;margin:25px 0;">
            {cta_html}
        </div>

        <p style="font-size:13px;color:#9ca3af;margin-top:20px;">
            This match will expire in 7 days if not accepted.
        </p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Golf Match Found", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"⛳ Golf match found for {match_day} — {others_str}",
            html_body=html_body,
        )

    def send_match_confirmed(
        self,
        to_email: str,
        player_name: str,
        match_day: str,
        overlap_start: str,
        overlap_end: str,
        suggested_tee_time: str,
        group_players: list[str],
        app_url: str = "",
    ) -> bool:
        """Sends an email when all players have accepted a match."""
        others = [n for n in group_players if n != player_name]
        others_str = ", ".join(others[:-1]) + f" and {others[-1]}" if len(others) > 1 else others[0] if others else ""

        match_url = f"{app_url}/signup?tab=my-matches" if app_url else ""
        cta_html = (
            f'<a href="{match_url}" style="display:inline-block;padding:12px 24px;background:#10b981;color:#fff;border-radius:8px;text-decoration:none;font-weight:600;margin-top:10px;">Book Your Tee Time</a>'
            if match_url
            else ""
        )

        content = f"""
        <h2>🎉 Everyone's In!</h2>
        <p>Hi {player_name},</p>
        <p>All players have confirmed the <strong>{match_day}</strong> match. Your group with {others_str} is locked in!</p>

        <div style="margin:20px 0;padding:20px;background:#ecfdf5;border-radius:10px;border:2px solid #10b981;">
            <div style="font-size:16px;font-weight:700;color:#047857;margin-bottom:12px;">
                Match Confirmed ✓
            </div>
            <div style="color:#4b5563;margin-bottom:6px;">
                📅 <strong>{match_day}</strong> · {overlap_start} – {overlap_end}
            </div>
            <div style="color:#4b5563;">
                🎯 Suggested tee time: <strong>{suggested_tee_time}</strong>
            </div>
        </div>

        <p><strong>Next step:</strong> Head to the app to book your tee time on ForeTees. The booking page will show available slots within your group's time window.</p>

        <div style="text-align:center;margin:25px 0;">
            {cta_html}
        </div>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Match Confirmed", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"🎉 {match_day} golf match confirmed — time to book!",
            html_body=html_body,
        )

    def send_match_declined(
        self,
        to_email: str,
        player_name: str,
        decliner_name: str,
        match_day: str,
        app_url: str = "",
    ) -> bool:
        """Sends an email when someone declines a match."""
        match_url = f"{app_url}/signup?tab=my-matches" if app_url else ""
        cta_html = (
            f'<a href="{match_url}" style="display:inline-block;padding:12px 24px;background:#047857;color:#fff;border-radius:8px;text-decoration:none;font-weight:600;margin-top:10px;">Check for New Matches</a>'
            if match_url
            else ""
        )

        content = f"""
        <h2>Match Update</h2>
        <p>Hi {player_name},</p>
        <p>{decliner_name} can't make the <strong>{match_day}</strong> match. No worries — we'll keep looking for new groups that work for your schedule.</p>

        <div style="text-align:center;margin:25px 0;">
            {cta_html}
        </div>

        <p style="font-size:13px;color:#9ca3af;">
            New matches are automatically found when players update their availability.
        </p>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Match Update", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"📋 {match_day} match update — {decliner_name} can't make it",
            html_body=html_body,
        )

    def send_match_player_accepted(
        self,
        to_email: str,
        player_name: str,
        accepter_name: str,
        match_day: str,
        accepted_count: int,
        total_count: int,
        app_url: str = "",
    ) -> bool:
        """Sends a nudge email when another player accepts (but not all yet)."""
        match_url = f"{app_url}/signup?tab=my-matches" if app_url else ""
        cta_html = (
            f'<a href="{match_url}" style="display:inline-block;padding:12px 24px;background:#047857;color:#fff;border-radius:8px;text-decoration:none;font-weight:600;margin-top:10px;">Accept Match</a>'
            if match_url
            else ""
        )

        content = f"""
        <h2>⏳ Your {match_day} Match Needs You!</h2>
        <p>Hi {player_name},</p>
        <p>{accepter_name} just accepted the <strong>{match_day}</strong> match — that's {accepted_count} of {total_count} players confirmed.</p>
        <p>We're waiting on your response to lock in the group.</p>

        <div style="text-align:center;margin:25px 0;">
            {cta_html}
        </div>
        """
        template = Template(self._get_base_template())
        html_body = template.render(subject="Match Waiting", content=content)

        return self._send_email(
            to_email=to_email,
            subject=f"⏳ {accepter_name} accepted — your {match_day} match needs you!",
            html_body=html_body,
        )

    def get_provider_status(self) -> dict[str, Any]:
        """Returns the configuration status of the current provider."""
        if not self.provider:
            return {"provider": "None", "configured": False}
        return self.provider.get_configuration_status()


# --- Global Service Instance ---

_email_service_instance: EmailService | None = None


def get_email_service() -> EmailService:
    """Provides a singleton instance of the EmailService."""
    global _email_service_instance
    if _email_service_instance is None:
        _email_service_instance = EmailService()
    return _email_service_instance
