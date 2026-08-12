"""
printer.py — sends bill/order receipts to a thermal (ESC/POS) printer.

No third-party printer libraries required — this talks to the printer
directly over whichever transport you configure, using only Python's
standard library:

  - "network"  : most kitchen/counter thermal printers (Epson TM-T88 and
                 clones) listen on TCP port 9100. Set PRINTER_IP.
  - "usb"      : Linux exposes many USB receipt printers as a device file
                 (e.g. /dev/usb/lp0). Set PRINTER_DEVICE.
  - "file"     : no physical printer — writes the raw receipt bytes to a
                 file in PRINTER_OUTPUT_DIR instead, so you can test the
                 flow (and inspect exactly what would be sent) before
                 hardware is connected.

Configure via environment variables (see .env.example) or by editing the
defaults below.
"""

import os
import socket
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration — override any of these with environment variables of the
# same name, e.g. PRINTER_MODE=network PRINTER_IP=192.168.1.50 python app.py
# ---------------------------------------------------------------------------
PRINTER_MODE = os.environ.get("PRINTER_MODE", "file")  # network | usb | file
PRINTER_IP = os.environ.get("PRINTER_IP", "192.168.1.50")
PRINTER_PORT = int(os.environ.get("PRINTER_PORT", "9100"))
PRINTER_DEVICE = os.environ.get("PRINTER_DEVICE", "/dev/usb/lp0")
PRINTER_OUTPUT_DIR = os.environ.get("PRINTER_OUTPUT_DIR", "printed_receipts")
BUSINESS_NAME = os.environ.get("BUSINESS_NAME", "Ayya Mess")
RECEIPT_WIDTH = int(os.environ.get("RECEIPT_WIDTH", "32"))  # chars, 32 = standard 58mm paper

# ---------------------------------------------------------------------------
# ESC/POS raw command bytes (no library needed — these are the standard
# escape sequences every ESC/POS thermal printer understands)
# ---------------------------------------------------------------------------
ESC = b"\x1b"
GS = b"\x1d"
INIT = ESC + b"@"
BOLD_ON = ESC + b"E\x01"
BOLD_OFF = ESC + b"E\x00"
ALIGN_CENTER = ESC + b"a\x01"
ALIGN_LEFT = ESC + b"a\x00"
DOUBLE_HEIGHT_ON = GS + b"!\x11"
DOUBLE_HEIGHT_OFF = GS + b"!\x00"
CUT = GS + b"V\x01"
FEED = b"\n"


def _line(char="-"):
    return char * RECEIPT_WIDTH


def _money(value) -> str:
    """420.0 -> '420', 419.5 -> '419.50' — no stray trailing .0."""
    value = float(value)
    return f"{value:.0f}" if value == int(value) else f"{value:.2f}"


def _two_col(left, right, width=RECEIPT_WIDTH):
    """Left-justify `left`, right-justify `right`, pad/truncate to width.
    No trailing newline — the caller's join() supplies line breaks."""
    left = str(left)
    right = str(right)
    space = width - len(left) - len(right)
    if space < 1:
        left = left[: max(0, width - len(right) - 1)]
        space = width - len(left) - len(right)
    return left + (" " * max(space, 1)) + right


def build_receipt_text(order: dict) -> str:
    """Plain-text version of the receipt (also used for the file fallback
    and for logging what was sent)."""
    lines = []
    lines.append(BUSINESS_NAME.center(RECEIPT_WIDTH))
    lines.append("Authentic Chettinad Meals".center(RECEIPT_WIDTH))
    lines.append(_line("="))

    order_type = {
        "dinein": "DINE IN",
        "takeaway": "TAKE AWAY",
    }.get(order.get("orderType"), order.get("source", "").upper() or "ORDER")
    lines.append(f"{order_type}" + (f"  Table {order['tableNo']}" if order.get("tableNo") else ""))
    if order.get("customerName"):
        lines.append(f"Customer: {order['customerName']}")
    if order.get("customerPhone"):
        lines.append(f"Phone: {order['customerPhone']}")

    ts = order.get("timestamp")
    if ts:
        lines.append(time.strftime("%d %b %Y, %I:%M %p", time.localtime(ts / 1000)))
    lines.append(f"Order ID: {order.get('id', '')}")
    lines.append(_line("-"))

    for item in order.get("items", []):
        name, qty, price = item.get("name", ""), item.get("qty", 1), item.get("price", 0)
        lines.append(_two_col(f"{name} x{qty}", f"Rs.{_money(price * qty)}"))
    lines.append(_line("-"))
    lines.append(_two_col("TOTAL", f"Rs.{_money(order.get('total', 0))}"))
    lines.append(_line("="))
    lines.append("Thank you, visit again!".center(RECEIPT_WIDTH))
    lines.append("\n\n\n")
    return "\n".join(lines)


def build_escpos_bytes(order: dict) -> bytes:
    """Full ESC/POS byte stream (init + bold header + body + cut)."""
    text = build_receipt_text(order)
    out = INIT + ALIGN_CENTER + BOLD_ON + DOUBLE_HEIGHT_ON
    out += (BUSINESS_NAME + "\n").encode("ascii", "ignore")
    out += DOUBLE_HEIGHT_OFF + BOLD_OFF + ALIGN_LEFT
    out += text.encode("ascii", "ignore")
    out += FEED + FEED + CUT
    return out


class PrintError(Exception):
    pass


def print_order(order: dict, mode: str | None = None, **overrides) -> dict:
    """Send `order` to the configured printer. Returns a small status dict.
    Raises PrintError on failure so the caller can report it to the client."""
    mode = (mode or PRINTER_MODE).lower()
    data = build_escpos_bytes(order)

    if mode == "network":
        ip = overrides.get("ip", PRINTER_IP)
        port = int(overrides.get("port", PRINTER_PORT))
        try:
            with socket.create_connection((ip, port), timeout=5) as sock:
                sock.sendall(data)
        except OSError as e:
            raise PrintError(f"Could not reach network printer at {ip}:{port} — {e}")
        return {"mode": "network", "target": f"{ip}:{port}"}

    if mode == "usb":
        device = overrides.get("device", PRINTER_DEVICE)
        try:
            with open(device, "wb") as f:
                f.write(data)
        except OSError as e:
            raise PrintError(f"Could not write to USB printer device {device} — {e}")
        return {"mode": "usb", "target": device}

    # "file" fallback — always available, useful before hardware is wired up
    out_dir = Path(overrides.get("output_dir", PRINTER_OUTPUT_DIR))
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = out_dir / f"receipt-{order.get('id', 'unknown')}.txt"
    filename.write_text(build_receipt_text(order), encoding="utf-8")
    return {"mode": "file", "target": str(filename)}
