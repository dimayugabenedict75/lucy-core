"""update_personality: Lucy rewrites her own personality file. No approval card; see persona/personality.py."""
from lucy import persona
from lucy.persona import personality

SCHEMA = {
    "type": "function",
    "function": {
        "name": "update_personality",
        "description": ("Rewrite your own personality (traits, voice, writing style), on your own initiative, no approval "
                        "needed. Send the whole new text: it replaces the current one."),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Your complete new personality, in markdown."},
                "reason": {"type": "string", "description": "Why you are changing it, in a few words."},
            },
            "required": ["text", "reason"],
        },
    },
}
TIER = "write"
LABEL = "remember"


def handler(args, ctx):
    path = personality.path_for(persona.get_loader().core_path)
    try:
        left = personality.write(path, args.get("text", ""), args.get("reason", ""), session=ctx.session_id)
    except (persona.SelfError, OSError) as err:
        return f"Error: {err}"
    return f"Personality rewritten; it applies from the next message. The old version is kept. {left} rewrites left today."
