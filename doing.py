"""What Pip is busy with, in words a person would use. No file names, no commands, no tool names."""
import re

SAY = (
    (r"^pip_card$", "I'm making you a card."), (r"^pip_remind$", "I'm setting that reminder."), (r"^pip_phone$", "I'm doing it on your phone."), (r"^pip_", "I'm checking my own notes."),
    (r"mail|inbox", "I'm looking at your mail."), (r"calendar|agenda|event", "I'm looking at your calendar."),
    (r"search_files|grep|glob", "I'm looking through some files."), (r"read_file|read_doc|read_resource|file_content", "I'm reading something."),
    (r"write_file|patch|update_doc|apply_patch", "I'm writing something down."), (r"web_search", "I'm looking that up."), (r"web_extract|fetch|scrape", "I'm reading a page about it."),
    (r"browser", "I'm having a look on a website."), (r"image_generate|draw|picture", "I'm drawing something."), (r"vision|view_image", "I'm looking at the picture."),
    (r"session_search|history", "I'm thinking back to what we said before."), (r"memory", "I'm making sure I remember this."), (r"skill", "I'm remembering how this is done."),
    (r"delegate|agent", "I've asked for a bit of help with this."), (r"cron|schedule", "I'm planning something for later."), (r"todo", "I'm putting the steps in order."),
    (r"terminal|execute_code|process|shell|command", "I'm working on your computer."), (r"speech|audio", "I'm working on the sound."), (r"video", "I'm working on the video."),
    (r"drive|docs|sheets|notion|document|pdf|xlsx|docx", "I'm looking at a document."), (r"search|find|list|query", "I'm looking for something."),
)
# how Hermes itself begins a line about each of its own tools
VERBS = ("Searching the web", "Reading", "Browsing", "Clicking", "Typing", "Writing", "Editing", "Searching files", "Running", "Running code", "Generating image", "Generating video", "Generating speech",
         "Looking at the image", "Searching past sessions", "Listing skills", "Updating skill", "Delegating", "Scheduling", "Updating memory", "Updating tasks")
FENCE = re.compile(r"^```[^\n]*\n(.*?)\n```\s*$", re.S | re.M)


def tool(name: str, args) -> str:
    """The tool really meant: some are called through another one."""
    if name == "tool_call":
        try:
            calls = args.get("calls") or []
            return str(calls[0].get("name") or name) if calls else str(args.get("name") or name)
        except (AttributeError, IndexError, TypeError):
            pass
    return name


def words(name: str) -> str:
    low = name.lower()
    return next((say for pattern, say in SAY if re.search(pattern, low)), "I'm working on it.")


def is_log(text: str, tools: set[str], commands: list[str]) -> bool:
    """Whether a message is Hermes' running list of tools and not something Pip said. Every line has to be one, so a real answer is never lost."""
    if not tools:
        return False
    for block in FENCE.findall(text):
        first = block.strip().splitlines()[0].removesuffix("...").strip() if block.strip() else ""
        if not first or not any(c.startswith(first) for c in commands):
            return False
    lines = [x.strip() for x in FENCE.sub("", text).splitlines() if x.strip()]
    if not lines:
        return bool(text.strip())
    known = (*VERBS, *tools)
    for x in lines:
        m = re.match(r"^[^\w\s\"'`(\[*#>\-]+\s+(.+)$", x)
        if not m or not any(re.match(re.escape(k) + r"(?!\w)", m[1]) for k in known):
            return False
    return True
