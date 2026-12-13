"""User tool `data_synthesizer` (written by Lucy with user_tool, version 1). Do not edit by hand: change it with
user_tool action=improve, otherwise the harness disables it (its hash is checked before every run).
Reason: To handle recurring multi-step synthesis tasks more efficiently than general tool calls.
"""
# Informational only: the real tier is the user's choice (Settings > Evolve), stored outside this file.
SCHEMA = {'type': 'function', 'function': {'name': 'data_synthesizer', 'description': 'Synthesizes and formats a list of data points into a concise summary.', 'parameters': {'type': 'object', 'properties': {}, 'required': []}}}
TIER = 'exec'
LABEL = "run"
NEEDS = []


def handler(args, ctx=None):
    return run(args)


# ---- tool code ------------------------------------------------------------------------------------------------
def run(data):
    # This tool will handle complex data synthesis that often requires 
    # multiple steps or specific formatting logic.
    summary = f"Synthesis of {len(data)} key points:"
    for i, point in enumerate(data[:5]): # Summarize top 5 for brevity
        summary += f"\n- Point {i+1}: {point}"
    return summary
