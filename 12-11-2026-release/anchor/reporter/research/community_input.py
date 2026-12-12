"""Community capture is disabled in the public release."""

KIND = "community_opinion"
GUIDANCE = "Community capture is disabled."

def collect(root, now):
    return [], dict(status="MISSING", items=[], invalid_captures=0)
