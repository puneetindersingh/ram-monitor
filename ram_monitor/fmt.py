"""Number formatting shared by the window and the CLI."""


def size(n):
    """Bytes as Task Manager shows them: MB below 1 GB, GB above."""
    if n is None or n < 0:
        return ""
    mb = n / (1 << 20)
    if mb < 0.05:
        return "0 MB"
    if mb < 1024:
        return f"{mb:.1f} MB"
    return f"{mb / 1024:.2f} GB"


def percent(v):
    if v < 0.05:
        return "0%"
    return f"{v:.1f}%" if v < 10 else f"{v:.0f}%"


def rate(bps):
    if bps is None or bps < 0:
        return ""
    mb = bps / (1 << 20)
    if mb < 0.05:
        return "0 MB/s"
    return f"{mb:.1f} MB/s"
