import os
import re

from src.clock import parse_quiet_hours
from dataclasses import dataclass, field


def normalize_phone(raw: str) -> str:
    return "".join(ch for ch in raw if ch.isdigit())


def admin_wa_number(raw: str) -> str:
    """Digits with the country code; a bare 10-digit Indian number gets 91 in front. Empty if it is not a number."""
    d = normalize_phone(raw or "")
    return "91" + d if len(d) == 10 else d


def reminder_mode(raw: str) -> str:
    """'own' or 'smara'. Anything else falls back to the default, 'own'."""
    value = (raw or "").strip().lower()
    return value if value in ("own", "smara") else "own"


def pc_allowed(settings, tenant_id) -> bool:
    """True if this shop may use its paired PC for browsing and the PC folder (PC_BROWSER_TENANTS)."""
    if settings is None:
        return True                                   # no settings at all: a bare test app
    raw = str(getattr(settings, "pc_browser_tenants", "") or "").strip()
    if raw == "*":
        return True
    return str(tenant_id or "").lower() in {t.strip().lower() for t in raw.split(",") if t.strip()}


def _chat_id(raw: str) -> int | None:
    """A Telegram chat id (a number, possibly negative for groups). Blank or not a number means not set."""
    try:
        return int((raw or "").strip())
    except ValueError:
        return None


@dataclass(frozen=True)
class Settings:
    database_url: str = ""
    continuum_url: str = "http://localhost:8000"
    continuum_api_key: str = ""
    wa_verify_token: str = ""
    wa_app_secret: str = ""
    signup_mode: str = "invite"       # invite = only people with a code; open = anyone who writes can start
    owner_daily_msgs: int = 300
    owner_daily_files: int = 30
    owner_daily_tokens: int = 4_000_000
    meta_app_id: str = ""            # Meta app used for Embedded Signup (shops connecting their own numbers)
    meta_es_config_id: str = ""      # Embedded Signup configuration id
    wa_access_token: str = ""
    wa_phone_number_id: str = ""
    wa_display_number: str = ""      # digits only, e.g. 919876543210: lets Desktop offer a one-tap WhatsApp sign-in link
    # Approved Meta template for reminders sent outside the 24h reply window ("" = text only)
    wa_reminder_template: str = ""
    wa_reminder_lang: str = "en"
    # order of the reminder template's variables; "shop" lets one shared number say which business is writing
    wa_reminder_params: str = "customer,invoice,amount,due"
    # How a reminder reaches the customer after the owner taps Send: "own" = the owner sends it from their own
    # WhatsApp via a wa.me link (no template or shared-number dependency); "smara" = from Smara's number
    reminder_send_mode: str = "own"
    # Shops that may use a PC browser and PC folder through a paired PC (comma-separated shop ids, or * for every shop).
    # Until Smara for Windows is released, everyone else browses with Smara's cloud browser and is never asked to pair a PC.
    # A bare Settings() (tests, local runs) allows every shop; production reads PC_BROWSER_TENANTS, where unset means none.
    pc_browser_tenants: str = "*"
    # Approved template that tells the owner "N items waiting" when their 24h window is closed
    wa_owner_template: str = ""
    wa_approved_template: str = ""   # approved template (one variable: what happened) telling a waitlisted person they are in
    telegram_bot_token: str = ""
    # Python sandbox: container (prod, isolated smara_sandbox), local (dev/tests only), off
    sandbox_mode: str = "local"
    sandbox_jobs_dir: str = "./data/sandbox-jobs"
    telegram_webhook_secret: str = ""
    # The Smara team's Telegram chat: ops alerts (owner messages that cannot be sent). None = log only.
    ops_telegram_chat_id: int | None = None
    admin_telegram_ids: tuple = ()      # Telegram ids that may use /invite, /waitlist ... (default: the ops chat)
    # Messages Smara starts by itself (collection cards, morning summary): True = for every shop (tests), False = only shops that opted in
    proactive_default: bool = True
    proactive_cards_per_day: int = 8      # most collection cards one shop gets in a day; the rest wait for tomorrow
    # One follow-up within 24 hours of someone's last message (loop/checkin.py). Production turns it on; FOLLOW_UP=off stops it
    checkin_on: bool = False
    admin_whatsapp_numbers: tuple = ()  # WhatsApp numbers (digits, with country code) that may use the same admin commands on WhatsApp
    smara_wa_number: str = ""           # Smara's own public WhatsApp number (digits), used to build wa.me invite links
    # Shared secret the Syntarus operator dashboard sends to read the Smara numbers (empty = that endpoint is off)
    ops_dashboard_token: str = ""
    # Public https origin of this server; enables tappable pay links in reminders
    public_base_url: str = ""
    # Google OAuth client (Google Cloud console, "Web application"). Empty = "Connect Google" is off.
    fcm_service_account: str = ""    # Firebase service account (JSON or base64 of it): wakes the Smara phone app; empty = off
    google_client_id: str = ""
    google_client_secret: str = ""
    # Swiggy MCP connector (Food and Instamart ordering from the chat): the Swiggy MCP server's base URL. Empty = off.
    # Sign-in returns to {public_base_url}/account/swiggy/callback.
    swiggy_base_url: str = ""
    # OpenAI-compatible chat endpoint; fast model by default, reasoning model on escalation
    llm_base_url: str = ""
    llm_api_key: str = ""
    # Comma-separated pool of keys for the same endpoint (each key adds its own requests-per-minute budget).
    # When set it replaces llm_api_key; see Settings.llm_keys().
    llm_api_keys: str = ""
    llm_model: str = "glm5.3-flash"
    llm_reasoning_model: str = ""
    llm_agent_model: str = ""
    llm_max_concurrency: int = 4
    llm_agent_rpm: float = 0
    llm_agent_burst: int = 4           # calls allowed at once before the per-minute pace applies (the provider allows a burst)
    llm_fallback_on_busy: bool = True  # False: the spare model is for real failures only (it shares the key's quota)
    brave_search_api_key: str = ""
    tavily_api_key: str = ""           # the search API tried first when set; Brave second; then the cloud browser
    llm_fallback_model: str = ""
    llm_reasoning_effort: str = ""        # "low": the agent model thinks less (faster, steadier); "" keeps the provider's default
    # Sarvam speech-to-text for voice notes (owner and customers). Empty key = voice notes are off.
    sarvam_api_key: str = ""
    sarvam_stt_url: str = "https://api.sarvam.ai/speech-to-text"
    # Files the owner sends (any type, up to 20 MB) are kept here permanently, one folder per shop (250 MB each), outside the database
    owner_files_dir: str = "./data/owner-files"
    # Signed Smara for Windows installers and latest.json, served to the app's updater (src/desktop_updates.py)
    desktop_releases_dir: str = "./data/desktop-releases"
    tick_seconds: int = 60
    digest_hour_ist: int = 9
    # Nothing proactive (cards, digests, reminders) goes out between these IST hours
    # 0/0 = never quiet for a bare Settings(); production gets 21-8 from load_settings (QUIET_HOURS_IST)
    quiet_start_hour: int = 0
    quiet_end_hour: int = 0


    def llm_keys(self) -> list[str]:
        """The LLM key pool: LLM_API_KEYS if set (comma-separated), else the single LLM_API_KEY.
        Duplicates are dropped. Keys are never logged; the LLM client refers to them as key#1, key#2."""
        pool = [k.strip() for k in self.llm_api_keys.split(",") if k.strip()] if self.llm_api_keys else []
        if not pool and self.llm_api_key:
            pool = [self.llm_api_key.strip()]
        return list(dict.fromkeys(pool))


def _secret(env, name: str) -> str:
    """NAME, or the contents of the file named by NAME_FILE (a Docker secret). Never printed."""
    path = env.get(f"{name}_FILE", "")
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return env.get(name, "")

def load_settings() -> Settings:
    env = os.environ
    return Settings(
        database_url=env.get("DATABASE_URL", ""),
        continuum_url=env.get("CONTINUUM_URL", "http://localhost:8000"),
        continuum_api_key=env.get("CONTINUUM_API_KEY", ""),
        wa_verify_token=env.get("WA_VERIFY_TOKEN", ""),
        wa_app_secret=env.get("WA_APP_SECRET", ""),
        signup_mode=env.get("SIGNUP_MODE", "invite"),
        owner_daily_msgs=int(env.get("OWNER_DAILY_MSGS", "300")),
        owner_daily_files=int(env.get("OWNER_DAILY_FILES", "30")),
        owner_daily_tokens=int(env.get("OWNER_DAILY_TOKENS", "4000000")),
        meta_app_id=env.get("META_APP_ID", ""),
        meta_es_config_id=env.get("META_ES_CONFIG_ID", ""),
        wa_access_token=env.get("WA_ACCESS_TOKEN", ""),
        wa_phone_number_id=env.get("WA_PHONE_NUMBER_ID", ""),
        wa_display_number=re.sub(r"\D", "", env.get("WA_DISPLAY_NUMBER", "")),
        wa_reminder_template=env.get("WA_REMINDER_TEMPLATE", ""),
        wa_reminder_lang=env.get("WA_REMINDER_LANG", "en"),
        wa_reminder_params=env.get("WA_REMINDER_PARAMS", "customer,invoice,amount,due"),
        wa_owner_template=env.get("WA_OWNER_TEMPLATE", ""),
        wa_approved_template=env.get("WA_APPROVED_TEMPLATE", ""),
        reminder_send_mode=reminder_mode(env.get("REMINDER_SEND_MODE", "own")),
        pc_browser_tenants=env.get("PC_BROWSER_TENANTS", ""),
        telegram_bot_token=env.get("TELEGRAM_BOT_TOKEN", ""),
        sandbox_mode=env.get("SANDBOX_MODE", "local"),
        sandbox_jobs_dir=env.get("SANDBOX_JOBS_DIR", "./data/sandbox-jobs"),
        telegram_webhook_secret=env.get("TELEGRAM_WEBHOOK_SECRET", ""),
        ops_telegram_chat_id=_chat_id(env.get("OPS_TELEGRAM_CHAT_ID", "")),
        admin_telegram_ids=tuple(i for i in (_chat_id(x) for x in env.get("ADMIN_TELEGRAM_IDS", "").split(",")) if i is not None),
        proactive_cards_per_day=int(env.get("PROACTIVE_CARDS_PER_DAY", "8") or 8),
        proactive_default=env.get("PROACTIVE_DEFAULT", "off").strip().lower() in ("on", "1", "true", "yes"),
        checkin_on=env.get("FOLLOW_UP", "on").strip().lower() in ("on", "1", "true", "yes"),
        admin_whatsapp_numbers=tuple(n for n in (admin_wa_number(x) for x in env.get("ADMIN_WHATSAPP_NUMBERS", "").split(",")) if n),
        smara_wa_number=normalize_phone(env.get("SMARA_WA_NUMBER", "")),
        ops_dashboard_token=env.get("OPS_DASHBOARD_TOKEN", ""),
        public_base_url=env.get("PUBLIC_BASE_URL", ""),
        fcm_service_account=env.get("FCM_SERVICE_ACCOUNT", "").strip(),
        google_client_id=env.get("GOOGLE_CLIENT_ID", "").strip(),
        google_client_secret=env.get("GOOGLE_CLIENT_SECRET", "").strip(),
        swiggy_base_url=env.get("SWIGGY_BASE_URL", "").strip().rstrip("/"),
        llm_base_url=env.get("LLM_BASE_URL", ""),
        llm_api_key=env.get("LLM_API_KEY", ""),
        llm_api_keys=env.get("LLM_API_KEYS", ""),
        llm_model=env.get("LLM_MODEL", "glm5.3-flash"),
        llm_reasoning_model=env.get("LLM_REASONING_MODEL", ""),
        llm_agent_model=env.get("LLM_AGENT_MODEL", ""),
        llm_max_concurrency=int(env.get("LLM_MAX_CONCURRENCY", "4")),
        llm_agent_rpm=float(env.get("LLM_AGENT_RPM", "0")),
        llm_agent_burst=int(env.get("LLM_AGENT_BURST", "4")),
        llm_fallback_on_busy=env.get("LLM_FALLBACK_ON_BUSY", "1").strip().lower() not in ("0", "false", "no", "off"),
        brave_search_api_key=env.get("BRAVE_SEARCH_API_KEY", ""),
        tavily_api_key=env.get("TAVILY_API_KEY", ""),
        llm_fallback_model=env.get("LLM_FALLBACK_MODEL", ""),
        llm_reasoning_effort=env.get("LLM_REASONING_EFFORT", ""),
        sarvam_api_key=env.get("SARVAM_API_KEY", ""),
        sarvam_stt_url=env.get("SARVAM_STT_URL", "https://api.sarvam.ai/speech-to-text"),
        owner_files_dir=env.get("OWNER_FILES_DIR") or "./data/owner-files",
        desktop_releases_dir=env.get("DESKTOP_RELEASES_DIR") or "./data/desktop-releases",
        tick_seconds=int(env.get("TICK_SECONDS", "60")),
        digest_hour_ist=int(env.get("DIGEST_HOUR_IST", "9")),
        quiet_start_hour=parse_quiet_hours(env.get("QUIET_HOURS_IST", "21-8"))[0],
        quiet_end_hour=parse_quiet_hours(env.get("QUIET_HOURS_IST", "21-8"))[1],
    )
