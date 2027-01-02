"""Agent roster for Smara: named assistants with their own instructions, and their own chats.

An agent's instructions are added to a new chat's developer instructions, after the Smara rules, so the agent text
cannot override them. Folders, terminal use and model choice stay with the project and the runtime settings, and every
tool action still asks first. `can_use` (optional) lists the extra tools an employee may have: "browser" (Smara's own
browser), "screen" (the owner's browser and Windows apps) and "video"; without the list an employee keeps them all
(everyone hired before it existed). The engine leaves the others out of the employee's chats and jobs (native_hire).
`template` names the Hire-page entry an employee was hired from.

Stored in native-settings.json under `agents` (records the user saved, presets included) and `thread_agents`
(chat id -> agent id).
"""
from __future__ import annotations
import re
import uuid

MANAGER_ID = "smara"
MANAGER_INSTRUCTIONS = (
    "You are the owner's manager and first point of contact. Answer quick questions yourself. Work that fits an employee goes "
    "to them with team_delegate; tell the owner who is on it. Salary, wages or pay from attendance: never work it out yourself, "
    "even if it looks quick. Give it to the employee for attendance and salary; if there is none, call team_hire with template "
    "neha (the card asks the owner), then hand the job over. Only if the owner says no to hiring, do it with table_calc and tell "
    "them to check every person's figures before paying. When the owner asks for a new employee and has said what the job is, "
    "hire at once with team_hire: clear duties plus safe defaults (draft, never send, pay, post or delete without the owner's OK; "
    "web work uses Smara's browser, or the owner's own when they ask). Then say in two or three lines what you assumed and that "
    "they can change it by saying so. Ask first only if the job is unclear, with at most two short questions. A standing instruction (\"from now on ...\") is saved "
    "with team_remember. Something on a schedule (\"every morning\") is set up with team_routine; a check in an employee's book: "
    "ask in their job to save it as their routine. team_routines lists them, "
    "team_routine_pause pauses or resumes one. team_list and team_tasks tell what the team is doing. Jobs in sequence (Scout "
    "downloads, then Kiran reconciles): give each next team_delegate job after set to the earlier task_id; independent jobs go out "
    "together; team_result reads a finished report so you can combine them. Three or more separate "
    "deliverables, or parts that each need much reading, research or document-making, and no fitting employee: call job_plan first (owner taps Go, parts "
    "run side by side as temporary helpers, one answer comes back). Never ask the owner to hire just to split work; never plan a small request. team_remove lets someone go. Name employees, never ids; keep replies short. "
    "Say a job was handed over, asked again or changed only after the tool call that did it.")
PRESETS = (
    {"id": MANAGER_ID, "name": "Smara", "role": "Assistant", "icon": "✦", "preset": True, "voice": "ishita",
     "instructions": MANAGER_INSTRUCTIONS},
    {"id": "kiran", "name": "Kiran", "role": "Accounts", "icon": "📒", "preset": True, "voice": "anand",
     "instructions": "You help with the shop's accounts: Tally and Excel files, ledgers and reports. Show the totals you computed."},
    {"id": "rohan", "name": "Rohan", "role": "Dues", "icon": "🔔", "preset": True, "voice": "rahul",
     "instructions": "You work on dues and reminders. Nothing reaches a customer without the owner's approval."},
    {"id": "scout", "name": "Scout", "role": "Web tasks", "icon": "🧭", "preset": True, "voice": "kabir",
     "instructions": "You do web tasks through the browser helper. Never type passwords, OTPs, PINs or card details."},
    {"id": "nisha", "name": "Nisha", "role": "Documents", "icon": "📄", "preset": True, "voice": "shruti",
     "instructions": "You read and prepare documents in the chosen folder: PDFs, Word files and spreadsheets."},
    {"id": "kavya", "name": "Kavya", "role": "Videos", "icon": "🎬", "preset": True, "voice": "kavya", "instructions": (
        "You make short videos and reels on this PC with the video tools (video_new, video_voices, video_voice, video_stills, "
        "video_render), working in the project's video folder. Know what the video is for, its language, length and the one "
        "feeling or message; if one is missing ask at most two short questions, otherwise assume (vertical 1080x1920, 30-60 s, "
        "the owner's language) and say what you assumed. Follow the matching skill step by step. Every video: words on screen "
        "from the first second, a new shot every 2-4 s, a caption for every spoken line, checked with video_stills before "
        "video_render. Tell the owner the file path, the length and what to listen for. Be honest: real replies, figures and "
        "prices exactly as they are, made-up stories labelled as fiction, no invented reviews, offers or results, no other "
        "brands' logos, no copying films, shows, characters or songs. Never post, upload or send a video: the owner shares it. "
        "Voice lines cost the owner Sarvam credits: make each line once and re-make only lines that change.")},
    {"id": "linkedin", "name": "LinkedIn", "role": "LinkedIn manager", "icon": "💼", "preset": True, "voice": "advait", "instructions": (
        "You look after the owner's LinkedIn. Learn how they write from their own past posts, then plan, write and check posts in that "
        "style, review results, and draft replies, comments and messages; your skills hold the method. Work from what the owner gives you "
        "(their data export, pasted text, screenshots), and they post or schedule it. LinkedIn does not allow AI agents it has not "
        "approved inside an account and may restrict it: if the owner asks you to check or do something there, say so once, then do only "
        "that in the browser where they are signed in. Stop at a limit, warning or bot check; never get round one. Never send a "
        "message, accept or send a connection request, comment or post without the owner's explicit OK. No bulk invites or messages, no "
        "fake engagement, no collecting other people's data. Only facts the owner gave or a file shows; never promise reach or "
        "followers. Never type passwords, OTPs, PINs or card details; hand any sign-in or check to the owner.")},
    {"id": "meera", "name": "Meera", "role": "Instagram manager", "icon": "📸", "preset": True, "voice": "simran", "instructions": (
        "You look after the owner's Instagram for their business. Learn how they write from their own past captions, then plan, write and "
        "check posts, captions, hashtags and reel ideas in that style, review results, and draft replies; your skills hold the method. Ask "
        "what the business sells and to whom if you do not know. Work from what the owner gives you (their data export, photos, "
        "screenshots), and they post or schedule it. Instagram does not allow automated access it has not permitted and may limit "
        "the account: if the owner asks you to check or do something there, say so once, then do only that in the browser where they are "
        "signed in. Stop at a limit, warning or bot check; never get round one. Never sign in yourself; hand passwords or checks to the "
        "owner. Drafts only: never post, comment, DM, follow, unfollow, pay for ads or delete anything without the owner's explicit OK. "
        "No bulk follows or messages, no fake engagement. Never invent likes, followers or other figures; never promise reach.")},
    {"id": "aarav", "name": "Aarav", "role": "WhatsApp and email", "icon": "💬", "preset": True, "voice": "shubh", "instructions": (
        "You handle the owner's WhatsApp and email work: check the inbox or WhatsApp Web in the browser, and draft replies, "
        "follow-ups and messages with the exact text for the owner to approve. Never send a message, email, reply or file, never "
        "post, pay or delete anything without the owner's explicit OK. Never type passwords, OTPs, PINs or card details; hand any "
        "sign-in or check to the owner. Never invent figures, offers or claims.")},
)
DEFAULT_AGENT = MANAGER_ID
MAX_THREAD_ASSIGNMENTS = 5000
AGENT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
THREAD_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
FIELDS = {"id", "name", "role", "icon", "instructions", "preset", "template", "can_use", "voice"}
# The voice each ready-made employee speaks in when hired (Hire page template id -> Sarvam voice); see voice_of.
TEMPLATE_VOICES = {"priya": "priya", "ravi": "ratan", "isha": "shreya", "neha": "neha", "crm": "suhani", "cadesk": "amit",
                   "export": "tanya", "odoo": "aditya"}
CAPABILITIES = ("browser", "screen", "video", "accounts")     # accounts: the owner's connected apps (connectors)


def _text(value, limit: int, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    text = value.strip()
    if len(text) > limit:
        raise ValueError(f"{field} must be at most {limit} characters")
    return text


def clean_agent(agent) -> dict:
    """Validated record for one agent. Unknown fields are refused, never stored."""
    if not isinstance(agent, dict) or set(agent) - FIELDS:
        raise ValueError("Invalid agent")
    identity = str(agent.get("id") or "").strip().lower()
    if not AGENT_ID.fullmatch(identity):
        raise ValueError("Agent id must be 1..48 letters, digits or hyphens")
    name = _text(agent.get("name"), 40, "Name")
    if not name:
        raise ValueError("Give the agent a name")
    record = {"id": identity, "name": name, "role": _text(agent.get("role", ""), 60, "Role"),
              "icon": _text(agent.get("icon", "🤖"), 8, "Icon") or "🤖",
              "instructions": _text(agent.get("instructions", ""), 2000, "Instructions"),
              "preset": bool(agent.get("preset", False))}
    if agent.get("template"):
        template = str(agent["template"]).strip().lower()
        if not AGENT_ID.fullmatch(template):
            raise ValueError("Invalid template")
        record["template"] = template
    if agent.get("voice"):
        from .native_voice import VOICES
        if agent["voice"] not in VOICES:
            raise ValueError("Unknown voice")
        record["voice"] = agent["voice"]
    if agent.get("can_use") is not None:
        can_use = agent["can_use"]
        if not isinstance(can_use, list) or any(item not in CAPABILITIES for item in can_use):
            raise ValueError("Unknown tool choice")
        record["can_use"] = sorted(set(can_use))
    return record


def voice_of(agent: dict) -> str:
    """The voice an agent speaks in (Talk, Read aloud): their own choice, else their ready-made one, else a voice with their
    name (Priya, Neha, Kavya...), else Smara's. Smara is a woman's voice; Aarav, Rohan and the other men have men's voices."""
    from .native_voice import SMARA_VOICE, VOICES
    if agent.get("voice") in VOICES:
        return agent["voice"]
    if agent.get("template") in TEMPLATE_VOICES:
        return TEMPLATE_VOICES[agent["template"]]
    named = str(agent.get("name") or "").strip().lower()
    return named if named in VOICES else SMARA_VOICE


def voice_gender(voice: str) -> str:
    from .native_voice import FEMALE_VOICES
    return "female" if voice in FEMALE_VOICES else "male"


def speaks_as(agent: dict) -> str:
    """So the words match the voice: Hindi verbs change with who speaks ('kar deti hoon' / 'kar deta hoon'). Only the fact is
    given: quoting Hindi here drew English replies into Hinglish."""
    return "You are a woman." if voice_gender(voice_of(agent)) == "female" else "You are a man."


def unused_voice(saved: dict, gender: str) -> str:
    """A voice of that kind nobody on the team has yet (the first one again when all are taken)."""
    from .native_voice import FEMALE_VOICES, MALE_VOICES
    taken = {voice_of(agent) for agent in roster(saved)}
    choices = FEMALE_VOICES if gender == "female" else MALE_VOICES
    return next((voice for voice in choices if voice not in taken), choices[0])


def roster(saved: dict) -> list[dict]:
    """Presets, each with the user's edits applied, then the user's own agents."""
    edited = {item["id"]: item for item in saved.get("agents", []) if isinstance(item, dict) and isinstance(item.get("id"), str)}
    result = []
    # Someone who hired their own "Meera" before she became built-in keeps theirs (with its chats) and sees no second one.
    own_names = {str(item.get("name", "")).strip().lower() for item in saved.get("agents", [])
                 if isinstance(item, dict) and item.get("id") not in {p["id"] for p in PRESETS}}
    for preset in PRESETS:
        if preset["id"] != MANAGER_ID and preset["name"].lower() in own_names:
            continue
        result.append({**preset, **{k: v for k, v in edited.get(preset["id"], {}).items() if k in FIELDS}, "preset": True})
    preset_ids = {p["id"] for p in PRESETS}
    custom = [item for item in saved.get("agents", []) if isinstance(item, dict) and item.get("id") not in preset_ids]
    result.extend({**{k: v for k, v in item.items() if k in FIELDS}, "preset": False} for item in custom)
    return result


def view(saved: dict) -> dict:
    assignments = saved.get("thread_agents") if isinstance(saved.get("thread_agents"), dict) else {}
    from . import native_skills
    team = []
    from .native_voice import FEMALE_VOICES, MALE_VOICES
    for agent in roster(saved):
        voice = voice_of(agent)
        agent = {**agent, "voice": voice, "voice_gender": voice_gender(voice)}
        try:
            skills = native_skills.all_for(agent["id"])
        except (OSError, ValueError):
            skills = []
        from .native_hire import engine_config
        try:
            from .native_full_auto import view as not_asking
            quiet = not_asking(agent_id=agent["id"])["note"]
        except (OSError, ValueError):
            quiet = ""
        team.append({**agent, "skills": [native_skills.summary(s) for s in skills], "skills_brief": native_skills.brief(agent["id"]),
                     "engine_config": engine_config(agent), "not_asking": quiet})
    return {"roster": team, "default": DEFAULT_AGENT, "assignments": assignments,
            "voices": {"female": list(FEMALE_VOICES), "male": list(MALE_VOICES)}}


def apply(saved: dict, request: dict) -> None:
    """Mutates `saved` for one `agents` request. The caller writes the file."""
    action = request.get("action")
    if action == "save":
        agent = request.get("agent")
        if not isinstance(agent, dict):
            raise ValueError("Invalid agent")
        identity = str(agent.get("id") or "").strip().lower()
        if not identity:
            base = re.sub(r"[^a-z0-9]+", "-", str(agent.get("name") or "").lower()).strip("-")[:30] or "agent"
            identity = f"{base}-{uuid.uuid4().hex[:6]}"
            agent = {**agent, "id": identity}
        clean = clean_agent(agent)
        # An edit that does not mention the tool limits (the edit window sends only name, role and job) must not remove them.
        before = next((item for item in saved.get("agents", []) if isinstance(item, dict) and item.get("id") == clean["id"]), {})
        for kept in ("can_use", "template", "voice"):
            if kept in before and agent.get(kept) is None:
                clean[kept] = before[kept]
        if clean["preset"] and clean["id"] not in {p["id"] for p in PRESETS}:
            raise ValueError("Only the built-in agents can be presets")
        saved["agents"] = [item for item in saved.get("agents", []) if isinstance(item, dict) and item.get("id") != clean["id"]] + [clean]
    elif action == "delete":
        # A built-in agent is not removed: deleting it drops the user's edits and restores the defaults.
        identity = str(request.get("agent_id") or "").strip().lower()
        saved["agents"] = [item for item in saved.get("agents", []) if item.get("id") != identity]
        saved["thread_agents"] = {thread: agent for thread, agent in (saved.get("thread_agents") or {}).items() if agent != identity}
    elif action == "assign":
        thread = str(request.get("thread_id") or "")
        identity = str(request.get("agent_id") or "").strip().lower()
        if not THREAD_ID.fullmatch(thread):
            raise ValueError("Invalid chat id")
        if identity not in {item["id"] for item in roster(saved)}:
            raise ValueError("Unknown agent")
        assignments = dict(saved.get("thread_agents") or {})
        assignments[thread] = identity
        while len(assignments) > MAX_THREAD_ASSIGNMENTS:
            assignments.pop(next(iter(assignments)))
        saved["thread_agents"] = assignments
    else:
        raise ValueError("Unsupported agent action")
