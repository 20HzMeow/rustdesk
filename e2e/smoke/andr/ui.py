"""Helpers over a `uiautomator dump` of the app."""
import re
import xml.etree.ElementTree as ET


def nodes(path):
    out = []
    for n in ET.parse(path).iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
        if not m:
            continue
        x0, y0, x1, y1 = map(int, m.groups())
        out.append({
            "text": n.get("text", ""),
            "desc": n.get("content-desc", ""),
            "hint": n.get("hint", ""),
            "cls": n.get("class", ""),
            "click": n.get("clickable") == "true",
            "enabled": n.get("enabled") == "true",
            "b": (x0, y0, x1, y1),
        })
    return out


def label(n):
    return (n["text"] or n["desc"]).strip()


def center(n):
    x0, y0, x1, y1 = n["b"]
    return (x0 + x1) // 2, (y0 + y1) // 2
