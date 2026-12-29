import os
import json
import tempfile
import matplotlib.pyplot as plt
import matplotlib
matplotlib.use("Agg")
_AVAILABLE_FONTS = {f.name for f in matplotlib.font_manager.fontManager.ttflist}
_PREFERRED_FONTS = [
    "Inter", "Segoe UI", "Helvetica Neue", "Arial", "Liberation Sans",
    "DejaVu Sans",
]
_VIDEO_FONT = next((name for name in _PREFERRED_FONTS if name in _AVAILABLE_FONTS), "DejaVu Sans")
matplotlib.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": [_VIDEO_FONT, "DejaVu Sans"],
    "font.weight": "normal",
    "axes.titleweight": "bold",
    "axes.labelweight": "bold",
    "axes.unicode_minus": False,
    "text.antialiased": True,
    "lines.antialiased": True,
    "patch.antialiased": True,
    "figure.subplot.hspace": 0.32,
    "figure.subplot.wspace": 0.20,
})
# headless无GUI后端，云服务器可用
from matplotlib.patches import Rectangle, Polygon, FancyBboxPatch, Circle, Ellipse, Wedge
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from fpdf import FPDF
from fpdf.enums import XPos, YPos
import io
import math as _math
import time as _time
import shutil
import subprocess
from PIL import Image
import cv2
import base64
from pathlib import Path

"""
High-Altitude Off-Grid Mine Hybrid Power — Final Complete
Features:
- Diesel turbo / NA altitude + temperature combined derating
- BESS real EMS dispatch with emergency SOC reserve zone
- Plotly charts: gauge, stacked bar, sankey power flow
- Export: hourly CSV, PDF(text-only report, no embedded charts), MP4 animation download in-browser
- CHANGED: Completely remove kaleido / moviepy; use matplotlib + ffmpeg for mp4 render
- MP4 layout: Topo-panel(top) + time-series curve(bottom)
- UI: side-by-side compact layout + pure-diesel vs hybrid bar comparison
Fix list:
1. Fixed gen_load() parameter mismatch crash
2. Remove ln=True deprecation, use fpdf2 XPos/YPos new API
3. pdf.output() new calling signature
4. ASCII text filter for Helvetica font
5. REMOVED kaleido dependency, PDF skip chart embedding
6. MP4: matplotlib frames + ffmpeg subprocess, tempfile auto-cleanup
7. Replace all use_container_width=True → width="stretch" remove streamlit deprecation warnings
8. Auto-generate max-30s demo clip after PDF built; local file for debug, web download button for client
Run: streamlit run mine_dispatch.py
"""

# ========== 唯一一份页面配置，放在最顶部，不能放进函数 ==========
st.set_page_config(
    page_title="China YANGTONG consulting — High-Altitude Mine Hybrid Power",
    layout="wide",
    initial_sidebar_state="expanded",
)

# -------------------------- Global Style Constants ---------------------------
GREEN_D = "#134E4A"
GREEN_M = "#0D9488"
GREEN_L = "#5FA8A0"
DEMO_BG = "#D8EFE9"
DEMO_PANEL = "#C6E7DF"
DEMO_PANEL_SOFT = "#D1ECE5"
DEMO_BORDER = "#9DCDC3"
INK = "#1F2937"
MUTED = "#6B7280"
RULE = "#D8DEDB"
RED = "#B91C1C"
AMBER = "#B45309"
C_LOAD = "#111827"
C_PV = "#0D9488"
C_WIND = "#4B7C8A"
C_DIESEL = "#B45309"
C_BESS = "#134E4A"
C_BASE = "#9CA3AF"
MONTH_KT = [0.62, 0.60, 0.58, 0.55, 0.53, 0.50, 0.48, 0.50, 0.55, 0.60, 0.62, 0.63]
MONTH_TMEAN = [-8.0, -6.0, -2.0, 3.0, 8.0, 13.0, 16.0, 15.0, 10.0, 3.0, -3.0, -7.0]

# -------------------------- PDF text filter: keep only ASCII printable ----------------
def filter_ascii_only(s: str) -> str:
    result_chars = []
    for ch in str(s):
        code = ord(ch)
        if 0x20 <= code <= 0x7E:
            result_chars.append(ch)
        else:
            result_chars.append("-")
    return "".join(result_chars)

# -------------------------- MP4 Animation generate: matplotlib + ffmpeg ----------------
def draw_topo_panel(ax, pv_mw, diesel_mw, bess_pwr, soc_pct, load_mw):
    ax.clear()
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 5)
    ax.axis("off")

    def add_box(x, y, w, h, title, val_text, fill_color="#f8f9fa", edge="#CBD5E1"):
        # Soft offset shadow and rounded card keep the exported frame compact.
        shadow = FancyBboxPatch(
            (x + 0.035, y - 0.045), w, h,
            boxstyle="round,pad=0.02,rounding_size=0.10",
            fc="#94A3B8", ec="none", alpha=0.18, zorder=1
        )
        ax.add_patch(shadow)
        rect = FancyBboxPatch(
            (x, y), w, h,
            boxstyle="round,pad=0.02,rounding_size=0.10",
            fc=fill_color, ec=edge, lw=1.35, zorder=2
        )
        ax.add_patch(rect)
        ax.add_patch(Rectangle((x, y + 0.10), 0.075, h - 0.20, fc=edge, ec="none", alpha=0.9, zorder=3))
        ax.text(x + w / 2 + 0.03, y + h - 0.25, title, ha="center", va="top",
                fontsize=9.2, weight="bold", color="#334155", zorder=4)
        ax.text(x + w / 2 + 0.03, y + 0.31, val_text, ha="center", va="center",
                fontsize=9.6, color="#0F172A", zorder=4)

    add_box(0.25, 3.25, 1.75, 1.22, "Solar PV", f"{pv_mw:.2f} MW", "#E6F7EE", "#0D9488")
    add_box(0.25, 1.62, 1.75, 1.22, "Diesel Gen", f"{diesel_mw:.2f} MW", "#FFF3E0", "#B45309")
    add_box(4.05, 2.28, 1.90, 1.22, "BESS", f"SOC {soc_pct:.1f}%\nPwr {bess_pwr:.2f} MW", "#E3F2FD", "#2563EB")
    add_box(7.55, 2.28, 1.75, 1.22, "Mine Load", f"{load_mw:.2f} MW", "#F3E5F5", "#111827")

    # Colored power-flow bands with direct MW labels.
    if bess_pwr >= 0:
        flows = [
            (2.00, 3.86, 4.02, 3.82, pv_mw, "#2563EB"),
            (2.00, 2.23, 4.02, 2.86, diesel_mw, "#B45309"),
            (5.98, 2.89, 7.52, 2.89, bess_pwr, "#0D9488"),
        ]
    else:
        flows = [
            (2.00, 3.86, 4.02, 3.18, pv_mw, "#2563EB"),
            (2.00, 2.23, 4.02, 2.52, diesel_mw, "#B45309"),
            (5.98, 2.89, 7.52, 2.89, -bess_pwr, "#60A5FA"),
        ]
    for x0, y0, x1, y1, value, color in flows:
        if value <= 0.01:
            continue
        lw = max(2.0, min(13.0, value * 2.4))
        ax.plot([x0, x1], [y0 - 0.035, y1 - 0.035], color="#0F172A", lw=lw + 1.2,
                alpha=0.10, solid_capstyle="round", zorder=1)
        ax.plot([x0, x1], [y0, y1], color=color, lw=lw, alpha=0.55,
                solid_capstyle="round", zorder=2)
        ax.plot([x0, x1], [y0 + lw * 0.012, y1 + lw * 0.012], color="white", lw=max(0.7, lw * 0.12),
                alpha=0.32, solid_capstyle="round", zorder=3)
        ax.text((x0 + x1) / 2, (y0 + y1) / 2 + 0.17, f"{value:.2f} MW", ha="center", va="bottom",
                fontsize=8.4, weight="bold", color="#0F172A",
                bbox=dict(boxstyle="round,pad=0.20", fc="white", ec="#CBD5E1", alpha=0.94), zorder=5)

    ax.text(5, 4.66, "Off-Grid Mine Hybrid System", ha="center", fontsize=10.5,
            weight="semibold", color="#1769A6")
    logo_path = _brand_logo_path()
    if logo_path is not None:
        try:
            img = Image.open(logo_path).convert("RGBA")
            ax.imshow(img, extent=[0.25, 0.65, 4.38, 4.78], zorder=5)
        except Exception:
            pass


def _draw_animation_sankey(ax, row):
    """Direct-label, gradient-like Sankey power flow for exported MP4 frames."""
    ax.clear()
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 5)
    ax.axis("off")
    pv = max(float(row["Solar PV (MW)"]), 0.0)
    diesel = max(float(row["Diesel Gen (MW)"]), 0.0)
    bess = float(row["BESS Power (MW)"])
    load = max(float(row["Mine Load (MW)"]), 0.0)
    max_value = max(pv, diesel, abs(bess), load, 0.01)
    scale = 1.18 / max_value

    def node(x, y, h, color, label):
        shadow = FancyBboxPatch(
            (x + 0.025, y - 0.025), 0.18, h,
            boxstyle="round,pad=0.01,rounding_size=0.035",
            fc="#0F172A", ec="none", alpha=0.16, zorder=2
        )
        ax.add_patch(shadow)
        ax.add_patch(FancyBboxPatch(
            (x, y), 0.18, h,
            boxstyle="round,pad=0.01,rounding_size=0.035",
            fc=color, ec="#0F172A", lw=0.55, alpha=0.96, zorder=3
        ))
        ax.text(x - 0.10, y + h / 2, label, ha="right", va="center", fontsize=8.8,
                color="#334155", weight="bold", zorder=5)

    def band(x0, x1, y0, y1, h0, h1, value, color):
        if value <= 0.01:
            return
        verts = [(x0, y0), (x1, y1), (x1, y1 + h1), (x0, y0 + h0), (x0, y0)]
        # Dark lower edge and translucent top highlight create a subtle 3D ribbon.
        ax.add_patch(Polygon(
            [(x, y - 0.035) for x, y in verts[:4]] + [(x0, y0 - 0.035)],
            closed=True, fc="#0F172A", ec="none", alpha=0.10, zorder=1
        ))
        ax.add_patch(Polygon(verts, closed=True, fc=color, ec="white", lw=0.35,
                             alpha=0.72, zorder=2))
        highlight = [
            (x0, y0 + h0 * 0.70), (x1, y1 + h1 * 0.70),
            (x1, y1 + h1 * 0.92), (x0, y0 + h0 * 0.92),
        ]
        ax.add_patch(Polygon(highlight, closed=True, fc="white", ec="none",
                             alpha=0.18, zorder=3))
        ax.text((x0 + x1) / 2, (y0 + y1 + h1) / 2, f"{value:.2f} MW", ha="center", va="center",
                fontsize=8.4, weight="bold", color="#0F172A",
                bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="#CBD5E1", alpha=0.95), zorder=6)

    pv_h, diesel_h = pv * scale, diesel * scale
    pv_y, diesel_y = 3.35 - pv_h / 2, 1.30 - diesel_h / 2
    node(0.30, pv_y, pv_h, "#0D9488", "PV")
    node(0.30, diesel_y, diesel_h, "#B45309", "Diesel")

    if bess >= 0:
        charge_h = bess * scale
        charge_y = 2.35 - charge_h / 2
        node(4.55, charge_y, charge_h, "#FCA5A5", "BESS Charge")
        band(0.48, 4.55, pv_y, charge_y, pv_h, charge_h, pv, "#60A5FA")
        band(0.48, 4.55, diesel_y, charge_y, diesel_h, max(diesel_h - charge_h, 0.02), diesel, "#FCA5A5")
        direct_diesel = max(diesel - bess, 0.0)
        if direct_diesel > 0.01:
            band(4.73, 8.75, diesel_y, 1.12, direct_diesel * scale, direct_diesel * scale,
                 direct_diesel, "#FCA5A5")
        node(8.75, 0.98, min(2.55, load * scale), "#0F766E", "Mine Load")
    else:
        discharge_h = -bess * scale
        discharge_y = 2.62 - discharge_h / 2
        node(4.55, discharge_y, discharge_h, "#5EEAD4", "BESS Discharge")
        band(0.48, 8.75, pv_y, 3.30, pv_h, pv_h, pv, "#60A5FA")
        band(0.48, 8.75, diesel_y, 1.28, diesel_h, diesel_h, diesel, "#FCA5A5")
        band(4.73, 8.75, discharge_y, 2.25, discharge_h, discharge_h, -bess, "#99D8CF")
        node(8.75, 0.98, min(2.55, load * scale), "#0F766E", "Mine Load")

    ax.text(5, 4.72, "Instant Power Flow Sankey Diagram (MW)", ha="center",
            fontsize=10.5, weight="semibold", color="#1769A6")


def _draw_demo_icon(ax, kind, x, y, scale=1.0):
    """Draw simple engineering icons in a soft isometric style."""
    s = scale
    if kind == "pv":
        ax.add_patch(FancyBboxPatch((x - 0.55*s, y - 0.30*s), 1.10*s, 0.62*s,
                     boxstyle="round,pad=0.01,rounding_size=0.05",
                     fc="#1D4ED8", ec="#93C5FD", lw=1.2, zorder=3))
        for i in range(1, 4):
            ax.plot([x - 0.55*s + i*0.275*s, x - 0.55*s + i*0.275*s],
                    [y - 0.28*s, y + 0.30*s], color="#BFDBFE", lw=0.8, zorder=4)
        for j in range(1, 3):
            ax.plot([x - 0.53*s, x + 0.53*s], [y - 0.30*s + j*0.20*s, y - 0.30*s + j*0.20*s],
                    color="#BFDBFE", lw=0.8, zorder=4)
        ax.plot([x, x], [y - 0.30*s, y - 0.55*s], color="#64748B", lw=2.2*s, zorder=2)
        ax.plot([x - 0.25*s, x + 0.25*s], [y - 0.55*s, y - 0.55*s], color="#64748B", lw=2.2*s, zorder=2)
    elif kind == "diesel":
        ax.add_patch(FancyBboxPatch((x - 0.55*s, y - 0.34*s), 1.10*s, 0.68*s,
                     boxstyle="round,pad=0.01,rounding_size=0.08",
                     fc="#F59E0B", ec="#B45309", lw=1.2, zorder=3))
        ax.add_patch(Rectangle((x + 0.35*s, y + 0.22*s), 0.18*s, 0.34*s, fc="#92400E", ec="#78350F", lw=0.8, zorder=4))
        ax.add_patch(Circle((x - 0.22*s, y), 0.17*s, fc="#FFF7ED", ec="#B45309", lw=1.0, zorder=4))
        ax.add_patch(Circle((x - 0.22*s, y), 0.07*s, fc="#B45309", zorder=5))
        for a in range(0, 360, 60):
            rad = np.deg2rad(a)
            ax.plot([x - 0.22*s, x - 0.22*s + 0.14*s*np.cos(rad)],
                    [y, y + 0.14*s*np.sin(rad)], color="#B45309", lw=1.0, zorder=5)
    elif kind == "bess":
        ax.add_patch(FancyBboxPatch((x - 0.62*s, y - 0.36*s), 1.18*s, 0.72*s,
                     boxstyle="round,pad=0.01,rounding_size=0.08",
                     fc="#ECFDF5", ec="#059669", lw=1.4, zorder=3))
        ax.add_patch(Rectangle((x + 0.57*s, y - 0.13*s), 0.12*s, 0.26*s, fc="#059669", zorder=4))
        for i in range(4):
            ax.add_patch(Rectangle((x - 0.48*s + i*0.25*s, y - 0.24*s), 0.18*s, 0.48*s,
                                    fc="#34D399", ec="#A7F3D0", lw=0.7, alpha=0.88, zorder=4))
    elif kind == "load":
        ax.add_patch(FancyBboxPatch((x - 0.52*s, y - 0.34*s), 0.78*s, 0.68*s,
                     boxstyle="round,pad=0.01,rounding_size=0.04",
                     fc="#CBD5E1", ec="#64748B", lw=1.1, zorder=3))
        ax.add_patch(Polygon([(x - 0.58*s, y + 0.34*s), (x - 0.13*s, y + 0.66*s),
                              (x + 0.32*s, y + 0.34*s)], closed=True,
                             fc="#94A3B8", ec="#64748B", lw=1.0, zorder=4))
        for dx in (-0.28, 0.02):
            for dy in (-0.16, 0.10):
                ax.add_patch(Rectangle((x + dx*s, y + dy*s), 0.13*s, 0.13*s,
                                        fc="#FEF3C7", ec="#D97706", lw=0.5, zorder=5))
        ax.add_patch(Polygon([(x + 0.34*s, y + 0.02*s), (x + 0.20*s, y - 0.16*s),
                              (x + 0.31*s, y - 0.16*s), (x + 0.20*s, y - 0.34*s),
                              (x + 0.48*s, y - 0.06*s), (x + 0.36*s, y - 0.06*s)],
                             closed=True, fc="#F59E0B", ec="#B45309", lw=0.6, zorder=6))


def _draw_demo_card(ax, x, y, w, h, title, value, subtitle, color, icon=None, soc=None):
    ax.add_patch(FancyBboxPatch((x, y), w, h,
                 boxstyle="round,pad=0.02,rounding_size=0.10",
                 fc=DEMO_PANEL, ec=DEMO_BORDER, lw=1.0, zorder=2))
    ax.add_patch(Rectangle((x, y + 0.10), 0.055, h - 0.20,
                           fc=color, ec="none", alpha=0.92, zorder=3))
    if icon:
        _draw_demo_icon(ax, icon, x + 0.34, y + h - 0.43, 0.54)
        tx = x + 0.72
    else:
        tx = x + 0.20
    text_w = max(0.2, w - (tx - x) - 0.18)
    ax.text(tx, y + h - 0.20, title.upper(), ha="left", va="top", fontsize=7.2,
            weight="bold", color="#64748B", zorder=4, clip_on=True)
    ax.text(tx, y + h - 0.56, value, ha="left", va="top", fontsize=11.2,
            weight="bold", color="#172033", zorder=4, clip_on=True)
    if soc is not None:
        ax.text(tx, y + 0.48, subtitle, ha="left", va="bottom", fontsize=6.9,
                color="#64748B", weight="normal", zorder=4, clip_on=True)
        bar_x, bar_y, bar_w, bar_h = x + 0.20, y + 0.16, w - 0.40, 0.10
        ax.add_patch(FancyBboxPatch((bar_x, bar_y), bar_w, bar_h,
                     boxstyle="round,pad=0.005,rounding_size=0.04",
                     fc="#E2E8F0", ec="none", zorder=3))
        ax.add_patch(FancyBboxPatch((bar_x, bar_y), bar_w * max(0.0, min(1.0, soc/100.0)), bar_h,
                     boxstyle="round,pad=0.005,rounding_size=0.04",
                     fc=color, ec="none", zorder=4))
    else:
        ax.text(tx, y + 0.18, subtitle, ha="left", va="bottom", fontsize=6.9,
                color="#64748B", weight="normal", zorder=4, clip_on=True)


def _draw_flow_pipe(ax, p0, p1, value, color, phase=0.0, max_value=5.0):
    """Slim animated energy line with soft glow, moving dashes and directional dots."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    length = max(1e-9, np.hypot(dx, dy))
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    ratio = min(1.0, max(value, 0.0) / max_value)
    base_lw = 1.35 + 1.05 * ratio

    # A restrained glow and thin colored core preserve a line rather than a pipe.
    ax.plot([x0, x1], [y0, y1], color=color, lw=base_lw + 4.2,
            alpha=0.13, solid_capstyle="round", zorder=2)
    ax.plot([x0, x1], [y0, y1], color="#164E63", lw=base_lw + 0.8,
            alpha=0.24, solid_capstyle="round", zorder=3)
    ax.plot([x0, x1], [y0, y1], color=color, lw=base_lw,
            alpha=0.96, solid_capstyle="round", zorder=4)
    ax.plot([x0, x1], [y0, y1], color="#FFFFFF", lw=max(0.45, base_lw * 0.18),
            alpha=0.50, solid_capstyle="round", zorder=5)

    # Small endpoint nodes.
    for px, py in ((x0, y0), (x1, y1)):
        ax.add_patch(Circle((px, py), 0.060, fc="#FFFFFF", ec=color,
                            lw=1.8, alpha=0.96, zorder=6))

    if value > 0.05:
        # Moving bright dashes show flow without making the line look like a pipe.
        dash_count = max(3, int(length / 0.48))
        for k in range(dash_count):
            t = (phase * 0.72 + k / dash_count) % 1.0
            center_t = t
            half = 0.030 + 0.018 * ratio
            ta = max(0.0, center_t - half)
            tb = min(1.0, center_t + half)
            ax.plot(
                [x0 + dx * ta, x0 + dx * tb],
                [y0 + dy * ta, y0 + dy * tb],
                color="#FFFFFF",
                lw=max(0.9, base_lw * 0.34),
                alpha=0.92,
                solid_capstyle="round",
                zorder=7,
            )

        # Directional particles.
        particle_count = max(2, int(length / 0.82))
        for k in range(particle_count):
            t = (phase * 0.55 + k / particle_count) % 1.0
            px, py = x0 + dx * t, y0 + dy * t
            ax.add_patch(Circle((px, py), 0.026 + 0.008 * ratio,
                                fc="#FFFFFF", ec=color, lw=1.0, zorder=8))


def _draw_demo_gauge(ax, soc, bess, phase):
    ax.clear()
    ax.set_xlim(0, 2.2)
    ax.set_ylim(0, 2.2)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    ax.set_facecolor(DEMO_BG)

    # The numeric scale is placed outside the needle sweep. The SOC value and
    # status are separate rows below the dial, with enough line spacing.
    cx, cy = 1.10, 1.42
    outer_r = 0.58
    dial_r = 0.47

    ax.add_patch(Circle((cx, cy), outer_r + 0.055, fc="#3E5961", ec="#1E343A", lw=1.1, zorder=4))
    ax.add_patch(Circle((cx, cy), outer_r, fc="#9FB8B4", ec="#6F8C88", lw=0.9, zorder=5))
    ax.add_patch(Circle((cx, cy), dial_r + 0.045, fc=DEMO_BG, ec="#8FBFB6", lw=1.0, zorder=6))
    ax.add_patch(Wedge((cx, cy), dial_r, 0, 180, width=0.085,
                       fc="#E4EEEC", ec="#CBDAD7", lw=0.6, zorder=7))

    value_angle = 180 - 180 * max(0.0, min(1.0, soc / 100.0))
    gauge_color = "#0F766E" if soc > 25 else "#D97706"
    ax.add_patch(Wedge((cx, cy), dial_r, value_angle, 180, width=0.085,
                       fc=gauge_color, ec="none", alpha=0.98, zorder=8))

    for tick in range(21):
        angle = np.deg2rad(180 - tick * 9)
        major = tick % 5 == 0
        r0 = dial_r - (0.075 if major else 0.045)
        r1 = dial_r - 0.012
        ax.plot([cx + r0 * np.cos(angle), cx + r1 * np.cos(angle)],
                [cy + r0 * np.sin(angle), cy + r1 * np.sin(angle)],
                color="#1E293B" if major else "#94A3B8",
                lw=1.5 if major else 0.75, zorder=10)

    for label, angle_deg in [("0", 180), ("50", 90), ("100", 0)]:
        angle = np.deg2rad(angle_deg)
        label_r = dial_r - 0.155
        ax.text(cx + label_r * np.cos(angle), cy + label_r * np.sin(angle),
                label, ha="center", va="center", fontsize=6.8,
                color="#334155", weight="bold", zorder=11)

    rad = np.deg2rad(value_angle)
    ux, uy = np.cos(rad), np.sin(rad)
    nx, ny = -uy, ux
    tip = (cx + 0.34 * ux, cy + 0.34 * uy)
    tail = (cx - 0.07 * ux, cy - 0.07 * uy)
    needle = [
        (tip[0], tip[1]),
        (cx + nx * 0.022, cy + ny * 0.022),
        (tail[0] + nx * 0.016, tail[1] + ny * 0.016),
        (tail[0] - nx * 0.016, tail[1] - ny * 0.016),
        (cx - nx * 0.022, cy - ny * 0.022),
    ]
    ax.add_patch(Polygon(needle, closed=True, fc="#111827", ec="#0F172A", lw=0.6, zorder=12))
    ax.add_patch(Circle((cx, cy), 0.065, fc="#475569", ec="#1E293B", lw=0.9, zorder=13))
    ax.add_patch(Circle((cx, cy), 0.039, fc="#E2E8F0", ec="#94A3B8", lw=0.7, zorder=14))
    ax.add_patch(Circle((cx, cy), 0.020, fc=gauge_color, ec="#0F172A", lw=0.4, zorder=15))

    ax.text(cx, 0.66, f"{soc:.1f}%", ha="center", va="center",
            fontsize=11.5, weight="bold", color="#0F172A", zorder=17)
    ax.text(cx, 0.515, "BESS SOC", ha="center", va="center",
            fontsize=6.2, weight="bold", color="#64748B", zorder=17)
    state = "CHARGING" if bess >= 0 else "DISCHARGING"
    state_color = "#0F766E" if bess >= 0 else "#B45309"
    ax.text(cx, 0.370, f"{state}  {abs(bess):.2f} MW", ha="center", va="center",
            fontsize=6.4, color=state_color, weight="bold", zorder=17)


def _draw_demo_dispatch_formula(ax, row):
    """Show the exact hourly EMS calculation used for the current frame."""
    pv = float(row["Solar PV (MW)"])
    load = float(row["Mine Load (MW)"])
    bess = float(row["BESS Power (MW)"])
    diesel = float(row["Diesel Gen (MW)"])
    charge = max(bess, 0.0)
    discharge = max(-bess, 0.0)

    if charge > 0.005:
        lines = [
            "EMS CALCULATION",
            f"PV direct = min(PV, Load) = {min(pv, load):.2f} MW",
            f"Surplus = PV - PV direct = {max(pv-load, 0.0):.2f} MW",
            f"Charge = min(Surplus, BESS limit) = {charge:.2f} MW",
            f"Diesel = max(Load - PV - BESS discharge, min load)",
        ]
    else:
        lines = [
            "EMS CALCULATION",
            f"PV direct = min(PV, Load) = {min(pv, load):.2f} MW",
            f"Residual = Load - PV direct = {max(load-pv, 0.0):.2f} MW",
            f"Discharge = min(Residual, BESS limit) = {discharge:.2f} MW",
            f"Diesel = max(Residual - Discharge, min load) = {diesel:.2f} MW",
        ]

    ax.add_patch(FancyBboxPatch((0.42, 0.42), 7.25, 1.18,
                 boxstyle="round,pad=0.015,rounding_size=0.08",
                 fc="#E8F6F2", ec=DEMO_BORDER, lw=0.8, alpha=0.96, zorder=2))
    ax.text(0.60, 1.48, lines[0], ha="left", va="top",
            fontsize=6.6, weight="bold", color="#0F4C5C", zorder=5)
    for i, line in enumerate(lines[1:]):
        ax.text(0.60, 1.30 - i * 0.185, line, ha="left", va="top",
                fontsize=6.0, color="#334155", weight="normal", zorder=5)


def _draw_demo_scene(ax, row, phase):
    ax.clear()
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 7)
    ax.axis("off")
    ax.set_facecolor(DEMO_BG)
    ax.add_patch(FancyBboxPatch((0.18, 0.12), 11.64, 6.70,
                 boxstyle="round,pad=0.02,rounding_size=0.16",
                 fc=DEMO_BG, ec=DEMO_BORDER, lw=1.1, zorder=0))
    ax.set_ylim(0, 7.35)
    pv = float(row["Solar PV (MW)"])
    diesel = float(row["Diesel Gen (MW)"])
    bess = float(row["BESS Power (MW)"])
    load = float(row["Mine Load (MW)"])
    soc = float(row["BESS SOC"]) * 100

    # Subtle engineering grid and ground plane.
    for gx in np.arange(0.55, 11.7, 0.75):
        ax.plot([gx, gx], [0.42, 5.95], color="#B8DED5", lw=0.55, alpha=0.58, zorder=1)
    for gy in np.arange(0.55, 6.0, 0.75):
        ax.plot([0.42, 11.58], [gy, gy], color="#B8DED5", lw=0.55, alpha=0.58, zorder=1)

    _draw_demo_card(ax, 0.34, 5.02, 2.34, 1.18, "Solar PV", f"{pv:.2f} MW",
                    "Renewable generation", "#0D9488", "pv")
    _draw_demo_card(ax, 0.34, 3.86, 2.34, 1.18, "Diesel Gen", f"{diesel:.2f} MW",
                    "Backup generation", "#B45309", "diesel")
    _draw_demo_card(ax, 4.38, 4.55, 2.58, 1.48, "BESS", f"{soc:.1f}%",
                    f"Power {bess:+.2f} MW", "#059669", "bess", soc)
    _draw_demo_card(ax, 9.12, 4.55, 2.48, 1.48, "Mine Load", f"{load:.2f} MW",
                    "Continuous demand", "#64748B", "load")

    max_value = max(pv, diesel, abs(bess), load, 1.0)
    _draw_flow_pipe(ax, (2.70, 5.58), (4.35, 5.18), pv, "#14B8A6", phase, max_value)
    _draw_flow_pipe(ax, (2.70, 4.45), (4.35, 4.92), diesel, "#F59E0B", phase, max_value)
    _draw_flow_pipe(ax, (6.99, 5.12), (9.09, 5.12), abs(bess), "#10B981", phase, max_value)

    # Compact line topology beneath the equipment cards.
    ax.add_patch(FancyBboxPatch((0.42, 2.12), 7.25, 1.02,
                 boxstyle="round,pad=0.02,rounding_size=0.10",
                 fc=DEMO_PANEL, ec=DEMO_BORDER, lw=1.0, alpha=0.98, zorder=2))
    ax.text(0.62, 3.01, "AC COLLECTOR LINE", ha="left", va="top",
            fontsize=8.0, weight="bold", color="#334155", zorder=5)
    bus_x = 3.72
    ax.plot([1.05, bus_x], [2.72, 2.72], color="#0D9488", lw=2.6, alpha=0.55, zorder=3)
    ax.plot([1.05, bus_x], [2.46, 2.46], color="#B45309", lw=2.6, alpha=0.55, zorder=3)
    ax.plot([bus_x, 6.85], [2.59, 2.59], color="#059669", lw=2.6, alpha=0.55, zorder=3)
    ax.plot([bus_x, bus_x], [2.33, 2.87], color="#334155", lw=3.8, solid_capstyle="round", zorder=4)
    for x, y, label, color in [
        (1.05, 2.72, "PV", "#0D9488"), (1.05, 2.46, "DIESEL", "#B45309"),
        (6.85, 2.59, "BESS / LOAD", "#059669")
    ]:
        ax.add_patch(Circle((x, y), 0.064, fc="white", ec=color, lw=1.6, zorder=5))
        ax.text(x, y - 0.18, label, ha="center", va="top", fontsize=7.8,
                weight="bold", color="#475569", zorder=5)
    for k in range(5):
        t = (phase + k / 5.0) % 1.0
        ax.add_patch(Circle((bus_x + (6.85 - bus_x) * t, 2.59), 0.030,
                            fc="white", ec="#059669", lw=0.9, zorder=6))

    _draw_demo_dispatch_formula(ax, row)

    ax.text(0.52, 6.96, "HYBRID MINE ENERGY FLOW", ha="left", va="center",
            fontsize=12.4, weight="bold", color="#172033")
    ax.text(0.52, 6.60, "PV · BESS · Diesel coordinated dispatch", ha="left", va="center",
            fontsize=8.0, color="#47635F", weight="normal")
    ax.add_patch(FancyBboxPatch((9.55, 6.54), 1.82, 0.32,
                 boxstyle="round,pad=0.01,rounding_size=0.08",
                 fc=DEMO_PANEL, ec=DEMO_BORDER, lw=0.8, zorder=4))
    ax.text(10.46, 6.70, "LIVE DISPATCH", ha="center", va="center",
            fontsize=7.4, weight="bold", color="#475569", zorder=5)


def _draw_demo_bars(ax, slice_df, current_idx):
    ax.clear()
    ax.set_facecolor(DEMO_BG)
    labels = ["PV", "Diesel", "BESS", "Load"]
    values = [
        float(slice_df["Solar PV (MW)"].iloc[-1]),
        float(slice_df["Diesel Gen (MW)"].iloc[-1]),
        abs(float(slice_df["BESS Power (MW)"].iloc[-1])),
        float(slice_df["Mine Load (MW)"].iloc[-1]),
    ]
    colors = ["#14B8A6", "#F59E0B", "#10B981", "#64748B"]
    bars = ax.bar(labels, values, color=colors, width=0.58, alpha=0.88, zorder=3)
    for bar, value in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + max(values)*0.035,
                f"{value:.2f}", ha="center", va="bottom", fontsize=9, weight="bold", color="#334155")
    ax.set_ylim(0, max(values) * 1.35 + 0.2)
    ax.set_ylabel("MW", fontsize=10.5, color="#47635F", weight="800")
    ax.set_title("Instant Power Balance", loc="left", fontsize=12.0, weight="bold", color="#172033", pad=8)
    ax.grid(axis="y", color="#E2E8F0", linewidth=0.7, zorder=0)
    ax.tick_params(labelsize=9.5, colors="#475569")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#CBD5E1")


def _draw_demo_load_balance(ax, slice_df, current_idx):
    ax.clear()
    ax.set_facecolor(DEMO_BG)
    x = np.arange(len(slice_df))
    pv = slice_df["Solar PV (MW)"].to_numpy(dtype=float)
    diesel = slice_df["Diesel Gen (MW)"].to_numpy(dtype=float)
    bess = slice_df["BESS Power (MW)"].to_numpy(dtype=float)
    load = slice_df["Mine Load (MW)"].to_numpy(dtype=float)
    bess_discharge = np.maximum(-bess, 0.0)
    bess_charge = np.maximum(bess, 0.0)
    ax.stackplot(x, pv, bess_discharge, diesel,
                 colors=["#14B8A6", "#059669", "#D97706"], alpha=0.58, zorder=1)
    ax.plot(x, load, color="#1F2937", lw=2.2, label="Mine Load", zorder=4)
    ax.fill_between(x, load, load + bess_charge, color="#60A5FA", alpha=0.20,
                    label="BESS Charge", zorder=2)
    ax.axvline(current_idx, color="#0F766E", lw=1.1, alpha=0.75, zorder=5)
    ax.set_title("Supply Stack vs Mine Load", loc="left", fontsize=10.6,
                 weight="bold", color="#172033", pad=22)
    ax.set_ylabel("MW", fontsize=8.0, color="#47635F", weight="800")
    ax.grid(axis="y", color="#E2E8F0", lw=0.65)
    ax.tick_params(labelsize=7.2, colors="#64748B")
    ax.legend(
        loc="upper left",
        bbox_to_anchor=(0.0, 1.16),
        ncol=2,
        frameon=False,
        fontsize=7.2,
        handlelength=2.0,
        columnspacing=1.4,
        borderpad=0.45,
    )
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#CBD5E1")


def _draw_demo_hourly_curve(ax, slice_df, current_idx):
    ax.clear()
    ax.set_facecolor(DEMO_BG)
    x = np.arange(len(slice_df))
    ax.fill_between(x, 0, slice_df["Solar PV (MW)"], color="#14B8A6", alpha=0.20, zorder=1)
    ax.plot(x, slice_df["Solar PV (MW)"], color="#0D9488", lw=1.8, label="PV", zorder=3)
    ax.plot(x, slice_df["Diesel Gen (MW)"], color="#D97706", lw=1.8, label="Diesel", zorder=3)
    ax.plot(x, slice_df["Mine Load (MW)"], color="#334155", lw=2.1, label="Load", zorder=4)
    ax.plot(x, slice_df["BESS Power (MW)"], color="#059669", lw=1.6, ls="--", label="BESS", zorder=3)
    ax.axvline(current_idx, color="#0F766E", lw=1.1, alpha=0.75, zorder=5)
    ax.set_title("Hourly Power Dispatch", loc="left", fontsize=9.4, weight="bold", color="#172033", pad=24)
    ax.set_ylabel("MW", fontsize=8.0, color="#47635F", weight="800")
    ax.grid(axis="y", color="#E2E8F0", lw=0.65)
    ax.tick_params(labelsize=7.2, colors="#64748B")
    ax.legend(
        loc="upper left",
        bbox_to_anchor=(0.0, 1.18),
        ncol=4,
        frameon=False,
        fontsize=6.6,
        handlelength=2.0,
        columnspacing=1.4,
        borderpad=0.45,
    )
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#CBD5E1")


def _draw_demo_soc_curve(ax, slice_df, current_idx):
    ax.clear()
    ax.set_facecolor(DEMO_BG)
    x = np.arange(len(slice_df))
    soc = slice_df["BESS SOC"].to_numpy(dtype=float) * 100.0
    ax.fill_between(x, 0, soc, color="#10B981", alpha=0.16, zorder=1)
    ax.plot(x, soc, color="#059669", lw=2.0, zorder=3)
    ax.axhline(20, color="#F59E0B", lw=1.0, ls=":", alpha=0.9)
    ax.axhline(90, color="#0D9488", lw=1.0, ls=":", alpha=0.9)
    ax.axvline(current_idx, color="#0F766E", lw=1.1, alpha=0.75)
    ax.set_ylim(0, 100)
    ax.set_title("BESS State of Charge", loc="left", fontsize=8.4, weight="bold", color="#172033", pad=9)
    ax.set_ylabel("SOC %", fontsize=8.0, color="#47635F", weight="800")
    ax.grid(axis="y", color="#E2E8F0", lw=0.65)
    ax.tick_params(labelsize=7.2, colors="#64748B")
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color("#CBD5E1")


def _draw_demo_savings(ax, savings):
    ax.clear()
    ax.set_axis_off()
    ax.set_facecolor(DEMO_BG)
    if not savings:
        ax.text(0.5, 0.5, "Savings data unavailable", ha="center", va="center",
                fontsize=9, color="#64748B")
        return

    base_fuel = float(savings.get("base_fuel_l", 0.0) or 0.0)
    hybrid_fuel = float(savings.get("hybrid_fuel_l", 0.0) or 0.0)
    saved_fuel = float(savings.get("fuel_saved_l", 0.0) or 0.0)
    net_saving = float(savings.get("net_saving_year", 0.0) or 0.0)
    maint_saving = float(savings.get("maintenance_saving", 0.0) or 0.0)
    fuel_cost_saving = max(base_fuel - hybrid_fuel, 0.0) * float(savings.get("fuel_price", 0.0) or 0.0)

    ax.text(0.03, 0.99, "DIESEL ONLY vs HYBRID", ha="left", va="top",
            fontsize=9.0, weight="bold", color="#172033")
    ax.text(0.97, 0.99, "ANNUAL SAVINGS", ha="right", va="top",
            fontsize=7.6, weight="800", color="#0F766E")

    # Five compact bars share one baseline. The labels and value labels occupy
    # separate vertical zones, preventing overlap with the bottom summary line.
    y0, bh = 0.34, 0.43
    bw = 0.105
    entries = [
        (base_fuel, "#B45309", "Diesel", f"{base_fuel/1000:.1f}k L", "fuel"),
        (hybrid_fuel, "#0D9488", "Hybrid", f"{hybrid_fuel/1000:.1f}k L", "fuel"),
        (fuel_cost_saving, "#14B8A6", "Fuel $", f"${fuel_cost_saving/1e6:.2f}M", "money"),
        (maint_saving, "#2DD4BF", "Maint.", f"${maint_saving/1e3:.0f}k", "money"),
        (net_saving, "#0F766E", "Net $", f"${net_saving/1e6:.2f}M", "money"),
    ]
    max_value = max(base_fuel, hybrid_fuel, fuel_cost_saving, maint_saving, net_saving, 1.0)
    for i, (value, color, label, value_text, _kind) in enumerate(entries):
        x = 0.035 + i * 0.19
        h = bh * max(value, 0.0) / max_value
        ax.add_patch(FancyBboxPatch((x, y0), bw, h,
                     boxstyle="round,pad=0.003,rounding_size=0.014",
                     fc=color, ec="none", alpha=0.92, zorder=2))
        ax.text(x + bw / 2, y0 + h + 0.022, value_text,
                ha="center", va="bottom", fontsize=6.8, weight="bold", color="#123C46")
        ax.text(x + bw / 2, y0 - 0.042, label, ha="center", va="top",
                fontsize=6.7, color="#47635F", weight="bold")
    ax.plot([0.025, 0.975], [y0, y0], color="#8FBFB6", lw=0.9)

    ax.text(0.5, 0.085,
            f"Saved {saved_fuel:,.0f} L/yr  ·  Net ${net_saving:,.0f}/yr",
            ha="center", va="center", fontsize=6.9, weight="bold", color="#0F766E")


def _draw_demo_energy_stats(ax, slice_df, row, economics=None):
    ax.clear()
    ax.set_axis_off()
    ax.set_facecolor(DEMO_BG)
    dt = 1.0
    trapz = getattr(np, "trapezoid", getattr(np, "trapz", None))
    if trapz is None:
        trapz = lambda y, x=None, dx=1.0: float(np.sum(y) * dx)
    pv_energy = float(trapz(slice_df["Solar PV (MW)"], dx=dt))
    diesel_energy = float(trapz(slice_df["Diesel Gen (MW)"], dx=dt))
    load_energy = float(trapz(slice_df["Mine Load (MW)"], dx=dt))
    bess_energy = float(trapz(slice_df["BESS Power (MW)"], dx=dt))
    renewable_share = 100.0 * pv_energy / max(load_energy, 1e-9)
    if economics:
        capex = float(economics.get("capex", 0.0) or 0.0)
        annual_save = float(economics.get("annual_save", 0.0) or 0.0)
        payback = economics.get("payback", np.nan)
        irr = float(economics.get("irr", 0.0) or 0.0)
        npv = float(economics.get("npv", 0.0) or 0.0)
        payback_text = f"{payback:.1f} yr" if np.isfinite(payback) else "N/A"
        stats = [
            ("Total CAPEX", f"${capex/1e6:.2f}M", "#0F766E"),
            ("Annual Saving", f"${annual_save/1e6:.2f}M", "#059669"),
            ("Payback", payback_text, "#B45309"),
            ("Project IRR", f"{irr*100:.1f}%", "#0D9488"),
            ("Project NPV", f"${npv/1e6:.2f}M", "#134E4A"),
        ]
        title = "INVESTMENT & RETURN"
    else:
        stats = [
            ("PV Energy", f"{pv_energy:.1f} MWh", "#0D9488"),
            ("Diesel Energy", f"{diesel_energy:.1f} MWh", "#D97706"),
            ("Load Energy", f"{load_energy:.1f} MWh", "#334155"),
            ("BESS Net", f"{bess_energy:+.1f} MWh", "#059669"),
            ("Renewable Share", f"{renewable_share:.1f}%", "#0F766E"),
        ]
        title = "CUMULATIVE ENERGY"
    for i, (title, value, color) in enumerate(stats):
        y = 0.84 - i * 0.158
        ax.add_patch(FancyBboxPatch((0.02, y - 0.064), 0.96, 0.108,
                     boxstyle="round,pad=0.008,rounding_size=0.028",
                     fc=DEMO_BG, ec=DEMO_BORDER, lw=0.8, zorder=1))
        ax.add_patch(Rectangle((0.02, y - 0.064), 0.014, 0.108,
                     fc=color, ec="none", alpha=0.88, zorder=2))
        ax.text(0.055, y, title, ha="left", va="center", fontsize=7.1,
                color="#47635F", weight="bold", zorder=2)
        ax.text(0.945, y, value, ha="right", va="center", fontsize=7.9,
                color=color, weight="bold", zorder=2)
    ax.text(0.025, 0.985, title, ha="left", va="top",
            fontsize=8.0, weight="bold", color="#172033")


def generate_offgrid_animation_bytes(
    sim_df, render_days=7, step=1, fps=10, min_duration=12.0,
    progress_callback=None, economics=None, savings=None
):
    source_df = sim_df[sim_df["day"] < render_days].copy()
    # Keep every hourly point when possible, but never make the demo shorter
    # than 12 seconds. If the dataset is short, reduce FPS instead of dropping
    # more hourly samples.
    requested_step = max(1, int(step))
    sub_df = source_df.iloc[::requested_step].copy().reset_index(drop=True)
    if len(sub_df) < 2:
        return None
    fps = max(1, min(int(fps), 30))
    if len(sub_df) / fps < min_duration:
        fps = max(1, int(np.floor(len(sub_df) / min_duration)))
    # For a very long dataset, sample enough frames to keep rendering manageable
    # while still retaining at least 12 seconds at the selected FPS.
    # Render at most 96 frames for the browser demo. The minimum-duration rule
    # lowers FPS first, so a 12-second clip remains available without rendering
    # hundreds of Matplotlib figures.
    max_frames = 96
    if len(sub_df) > max_frames:
        keep_step = int(np.ceil(len(sub_df) / max_frames))
        sub_df = sub_df.iloc[::keep_step].copy().reset_index(drop=True)
        if len(sub_df) / fps < min_duration:
            fps = max(1, int(np.floor(len(sub_df) / min_duration)))
    tmpdir = tempfile.mkdtemp()
    mp4_path = os.path.join(tmpdir, "out.mp4")
    total_frames = len(sub_df)
    fig = None
    try:
        # Create the figure and axes once. The drawing helpers clear their own
        # axes, so repeated figure/gridspec creation is avoided.
        fig = plt.figure(figsize=(16, 10), dpi=96, facecolor=DEMO_BG)
        # Reference layout from the supplied position image:
        # top-left topology, top-right investment KPI; middle-left supply
        # stack; middle-right gauge/SOC and dispatch; bottom-left savings.
        ax_scene = fig.add_axes([0.035, 0.585, 0.635, 0.335])
        ax_stats = fig.add_axes([0.705, 0.585, 0.260, 0.335])
        ax_load = fig.add_axes([0.035, 0.300, 0.590, 0.225])
        ax_gauge = fig.add_axes([0.645, 0.345, 0.145, 0.190])
        ax_soc = fig.add_axes([0.800, 0.390, 0.165, 0.135])
        ax_curve = fig.add_axes([0.650, 0.080, 0.315, 0.215])
        ax_savings = fig.add_axes([0.035, 0.055, 0.590, 0.195])
        title_text = fig.text(0.035, 0.975, "", ha="left", va="top",
                              fontsize=13.5, weight="bold", color="#0F4C5C")

        for idx, row in sub_df.iterrows():
            hour = int(row["Hour"])
            day = int(row["day"])
            soc = float(row["BESS SOC"]) * 100.0
            bess = float(row["BESS Power (MW)"])
            slice_data = sub_df.iloc[:idx + 1]

            phase = idx / max(1, len(sub_df)-1)
            _draw_demo_scene(ax_scene, row, phase)
            _draw_demo_gauge(ax_gauge, soc, bess, phase)
            _draw_demo_energy_stats(ax_stats, slice_data, row, economics)
            _draw_demo_savings(ax_savings, savings)
            _draw_demo_hourly_curve(ax_curve, slice_data, idx)
            _draw_demo_soc_curve(ax_soc, slice_data, idx)
            _draw_demo_load_balance(ax_load, slice_data, idx)
            title_text.set_text(
                f"China YANGTONG consulting  |  Day {day+1}, Hour {hour:02d}"
            )

            frame_png = os.path.join(tmpdir, f"frame_{idx:06d}.png")
            fig.savefig(frame_png, format="png", facecolor=fig.get_facecolor(),
                        dpi=96, pil_kwargs={"compress_level": 1})
            if (idx + 1) % 12 == 0 or idx + 1 == total_frames:
                print(f"[MP4] rendered {idx + 1}/{total_frames} frames", flush=True)
            if progress_callback is not None:
                progress_callback((idx + 1) / max(1, total_frames),
                                  f"Rendering frame {idx + 1}/{total_frames}")

        pattern = os.path.join(tmpdir, "frame_%06d.png")
        cmd = [
            "ffmpeg", "-y",
            "-framerate", str(fps),
            "-i", pattern,
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            mp4_path
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        with open(mp4_path, "rb") as f:
            mp4_buf = f.read()
        return mp4_buf
    finally:
        if fig is not None:
            plt.close(fig)
        shutil.rmtree(tmpdir, ignore_errors=True)


def generate_step_summary_video(
    base_fuel_l,
    hybrid_fuel_l,
    fuel_saved_l,
    soc_val,
    bess_rated_mwh,
    fps=12,
    total_duration=12,
    fuel_price=1.0,
    maintenance_saving=0.0,
    net_saving_year=0.0
):
    """
    分阶段出场短视频：
    0-2s 标题
    2-4s 油耗柱状图滑入
    4-7s SOC仪表盘指针动态转动
    7-12s 全部指标定格
    返回 bytes 字节流,用于streamlit下载
    """
    fuel_saved_pct = fuel_saved_l / base_fuel_l * 100
    energy_mwh = soc_val / 100 * bess_rated_mwh
    total_frames = int(fps * total_duration)
    tmpdir = tempfile.mkdtemp()
    mp4_out = os.path.join(tmpdir, "summary_step.mp4")
    w_fig, h_fig = 1400, 900
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    vw = cv2.VideoWriter(mp4_out, fourcc, fps, (w_fig, h_fig))
    for frame_idx in range(total_frames):
        t = frame_idx / fps
        fig = make_subplots(
            rows=2, cols=2,
            specs=[
                [{"type":"bar"}, {"type":"indicator"}],
                [{"type":"indicator"}, {"type":"indicator"}]
            ],
            subplot_titles=[
                "Diesel Only vs Hybrid: Annual Savings" if t>=2 else "",
                "BESS SOC" if t>=4 else "",
                "BESS Stored Energy(MWh)" if t>=7 else "",
                "Net Annual Saving(USD)" if t>=7 else ""
            ],
            vertical_spacing=0.22,
            horizontal_spacing=0.18
        )
        # 0-2s 只显示主标题
        show_bar = t >= 2
        show_gauge = t >=4
        show_bottom_metrics = t >=7
        # 柱状图，t=2-4做简单透明度模拟滑入
        fuel_cost_saving = max(base_fuel_l - hybrid_fuel_l, 0.0) * float(fuel_price)
        comp_df = pd.DataFrame({
            "Scenario":["Diesel Only\nFuel Cost", "Hybrid\nFuel Cost", "Fuel Cost\nSaved"],
            "Annual Saving (USD)":[base_fuel_l * fuel_price, hybrid_fuel_l * fuel_price, fuel_cost_saving]
        })
        bar_alpha = min(1.0, (t-2)/2.0) if show_bar else 0.0
        fig.add_trace(go.Bar(
            x=comp_df["Scenario"],
            y=comp_df["Annual Saving (USD)"],
            marker_color=["#B45309", "#0D9488", "#0F766E"],
            text=[f"${v:,.0f}" for v in comp_df["Annual Saving (USD)"]],
            textposition="outside",
            opacity=bar_alpha
        ), row=1, col=1)
        # SOC仪表盘：4-7秒指针从0转动到真实soc_val
        if show_gauge:
            gauge_progress = min(1.0, (t-4)/3.0)
            current_gauge_val = soc_val * gauge_progress
        else:
            current_gauge_val = 0
        fig.add_trace(go.Indicator(
            mode="gauge+number",
            value=current_gauge_val,
            gauge={
                "axis":{"range":[0,100]},
                "bar":{"color":"#3498db"},
                "steps":[
                    {"range":[0,30],"color":"#e74c3c"},
                    {"range":[30,80],"color":"#f39c12"},
                    {"range":[80,100],"color":"#2ecc71"}
                ]
            }
        ), row=1, col=2)
        # 下方两个指标，7秒之后显示
        if show_bottom_metrics:
            fig.add_trace(go.Indicator(
                mode="number+delta",
                value=energy_mwh,
                number={"valueformat":".3f"}
            ), row=2, col=1)
            fig.add_trace(go.Indicator(
                mode="number",
                value=net_saving_year,
                number={"valueformat":".0f", "prefix":"$"}
            ), row=2, col=2)
        fig.update_layout(
            width=w_fig, height=h_fig,
            title={
                "text":"Hybrid PV+BESS+Diesel Performance Summary",
                "x":0.5, "font":{"size":17, "color":"#1769A6", "family":"Inter, Arial"}
            },
            template="plotly_white",
            showlegend=False,
            margin=dict(t=62)
        )
        if _brand_logo_path() is not None:
            fig.add_layout_image(dict(
                source=str(_brand_logo_path()), xref="paper", yref="paper",
                x=0.012, y=0.995, sizex=0.035, sizey=0.07,
                xanchor="left", yanchor="top", layer="above"
            ))
        fig.update_yaxes(title_text="Annual Cost / Saving (USD)", row=1, col=1)
        if _brand_logo_path() is not None:
            fig.add_layout_image(dict(
                source=str(_brand_logo_path()), xref="paper", yref="paper",
                x=0.985, y=1.012, sizex=0.035, sizey=0.07,
                xanchor="right", yanchor="top", layer="above"
            ))
        png_path = os.path.join(tmpdir, f"f_{frame_idx:06d}.png")
        fig.write_image(png_path, scale=1)
        img = cv2.imread(png_path)
        vw.write(img)
    vw.release()
    # 读取为bytes返回
    with open(mp4_out,"rb") as f:
        buf = f.read()
    shutil.rmtree(tmpdir, ignore_errors=True)
    return buf

# -------------------------- Weather / Irradiance ----------------------------
def clear_sky(doy, hour, lat=28.0, alt=4500.0):
    rad = _math.radians
    decl = rad(23.45 * _math.sin(rad(360.0 / 365.0 * (doy - 81))))
    ha = rad(15.0 * (hour - 12.0))
    latr = rad(lat)
    zen = _math.acos(max(-1.0, min(1.0,
        _math.sin(latr) * _math.sin(decl)
        + _math.cos(latr) * _math.cos(decl) * _math.cos(ha)
    )))
    elev = _math.pi / 2.0 - zen
    if elev <= 0.0:
        return 0.0, 0.0, 0.0
    pressure = 1013.0 * _math.exp(-alt / 8434.0)
    airmass = 1.0 / max(0.05, _math.sin(elev))
    dni = 1361.0 * (1.0 + 0.033 * _math.cos(rad(360.0 * doy / 365.0))) \
        * _math.exp(-0.14 * airmass) * (pressure / 1013.0) ** 0.4
    ghi = dni * _math.sin(elev) * (0.7 + 0.3 * _math.sin(elev))
    dhi = ghi * 0.12 + 20.0 * _math.sin(elev)
    return max(0.0, dni), max(0.0, ghi), max(0.0, dhi)

def gen_weather(days, seed=42, lat=28.0, alt=4500.0):
    rng = np.random.default_rng(seed)
    rows = []
    cloudy = False
    for d in range(days):
        doy = d + 1
        month = min(11, int(doy / 30.44))
        kt = MONTH_KT[month]
        tmean = MONTH_TMEAN[month]
        for h in range(24):
            if rng.random() < 0.5:
                cloudy = rng.random() < (0.60 if cloudy else 0.15)
            cloud_f = rng.uniform(0.55, 0.85) if cloudy else rng.uniform(0.92, 1.0)
            dni, ghi, dhi = clear_sky(doy, h, lat, alt)
            ghi *= kt * cloud_f
            dni *= kt * cloud_f
            dhi = ghi * 0.14 + 15.0 * max(0.0, ghi / 1000.0)
            diurnal = 9.0 * _math.sin(_math.radians(15.0 * (h - 9.0)))
            t_amb = tmean + diurnal + rng.normal(0.0, 2.5)
            wind = max(0.0, rng.weibull(1.8))
            rows.append((d, doy, h, dni, ghi, dhi, cloud_f, t_amb, wind))
    return rows

def gen_load(days, peak, seed=7):
    rng = np.random.default_rng(seed)
    out = []
    for d in range(days):
        fault_h = -1
        if rng.random() < 0.30:
            fault_h = int(rng.integers(0, 24))
        for h in range(24):
            if h < 8:
                base = 0.60
            elif h < 16:
                base = 1.00
            else:
                base = 0.80
            noise = rng.normal(1.0, 0.04)
            val = peak * base * noise
            if h == fault_h:
                val *= 0.35
            out.append(max(0.05 * peak, val))
    return out

# -------------------------- Derating Functions ------------------------------
def derate_genset(altitude, site_amb_temp, aspiration="Turbocharged", ref_temp=25.0):
    alt = float(altitude)
    t_amb = float(site_amb_temp)
    if aspiration == "Turbocharged":
        if alt <= 1000:
            f_alt = 1.0
        else:
            delta_km = (alt - 1000.0)/1000.0
            f_alt = max(0.60, 1.0 - 0.04 * delta_km)
    else:
        if alt <=1000:
            f_alt =1.0
        else:
            delta_km = (alt -1000.0)/1000.0
            f_alt = max(0.50,1.0 -0.07*delta_km)
    delta_t = max(0.0, t_amb - ref_temp)
    f_temp = 1.0 - 0.015 * (delta_t /5.0)
    f_temp = max(f_temp,0.70)
    return {"f_alt":f_alt, "f_temp":f_temp, "f_total":f_alt*f_temp}

def derate_pv(altitude, t_cell, soiling_pct, snow_pct):
    alt_gain = min(0.18, 0.35 * altitude /1000.0)
    f_temp = 1.0 -0.0035*max(0, t_cell-25.0)
    f_soil = 1.0 - soiling_pct/100.0
    f_snow =1.0 - snow_pct/100.0
    f_inv_alt = max(0.97, 1.0 - max(0.0,(altitude-2000.0)/1000.0)*0.006)
    return (1.0+alt_gain)*f_temp*f_soil*f_snow*f_inv_alt

def derate_bess(t_min):
    return max(0.80,1.0 - max(0.0, (-10.0 - t_min))*0.006)

def pv_kw(ghi, alt, pv_kwp, soiling_pct, snow_pct, t_amb):
    t_cell = t_amb + 26.0
    corr = derate_pv(alt, t_cell, soiling_pct, snow_pct)
    return max(0.0, pv_kwp * corr * ghi /1000.0)

# -------------------------- BESS-EMS Simulation Core ------------------------
def simulate_year(pv_kwp=4500.0, bess_mwh=8.0, bess_mw=2.0, diesel_rated=6.0,
                  alt=4500.0, t_amb=-2.0, t_min=-25.0, soiling=4.0, snow=3.0,
                  sfc=0.23, fuel_price=1.35, peak_load=5.6, days=365, seed=42,
                  aspiration="Turbocharged", min_diesel_load_pct=30.0,
                  soc_emergency_floor=0.15, soc_absolute_floor=0.10, soc_hi=0.95):
    weather = gen_weather(days, seed,28.0,alt)
    loads = gen_load(days, peak_load, seed+1)
    derate_g = derate_genset(alt, t_amb, aspiration=aspiration)
    f_batt = derate_bess(t_min)
    diesel_site_rated_mw = diesel_rated * derate_g["f_total"]
    bess_usable = bess_mwh * f_batt
    soc =0.55
    rows=[]
    rng = np.random.default_rng(seed+2)
    for i,(d,doy,h,dni,ghi,dhi,cf,ta,ws) in enumerate(weather):
        load_kw = loads[i]*1000.0
        pv_kw_val = pv_kw(ghi, alt, pv_kwp, soiling, snow, ta)
        pv_direct = min(pv_kw_val, load_kw)
        surplus_pv = pv_kw_val - pv_direct
        residual_load = load_kw - pv_direct
        bess_max_charge_kw = min(bess_mw*1000.0, max(0.0,(soc_hi-soc)*bess_usable*1000.0))
        bess_max_discharge_kw = min(bess_mw*1000.0, max(0.0,(soc-soc_emergency_floor)*bess_usable*1000.0))
        charge_kw =0.0
        discharge_kw=0.0
        if surplus_pv>1e-3:
            charge_kw = min(surplus_pv, bess_max_charge_kw)
        elif residual_load>1e-3:
            discharge_kw = min(residual_load, bess_max_discharge_kw)
        after_bess_residual = residual_load-discharge_kw
        diesel_req_kw = max(0.0, after_bess_residual)
        min_diesel_kw = diesel_site_rated_mw*1000.0*(min_diesel_load_pct/100.0)
        max_diesel_kw = diesel_site_rated_mw*1000.0
        if diesel_req_kw>1e-3:
            diesel_kw = min(max_diesel_kw, max(min_diesel_kw, diesel_req_kw))
        else:
            diesel_kw=0.0
        soc = soc + (discharge_kw-charge_kw)/(bess_usable*1000.0)
        soc = max(soc_absolute_floor, min(soc_hi, soc))
        if diesel_kw>10.0:
            load_factor = diesel_kw/(diesel_site_rated_mw*1000.0)
            sfc_actual = sfc*(0.92+0.18*max(0.0,1.0-load_factor))
        else:
            sfc_actual=0.0
        fuel_l = diesel_kw*sfc_actual
        cost_usd = fuel_l*fuel_price
        co2_kg = fuel_l*2.68
        rows.append({
            'day':d, 'doy':doy, 'Hour':h,
            'Mine Load (MW)': load_kw/1000.0,
            'Solar PV (MW)': pv_kw_val/1000.0,
            'Wind (MW)':0.0,
            'BESS Power (MW)': (discharge_kw-charge_kw)/1000.0,
            'BESS SOC': soc,
            'Diesel Gen (MW)': diesel_kw/1000.0,
            'Diesel L/h': fuel_l,
            'timestamp':f'day{doy:03d}_{h:02d}h',
            'ghi':ghi, 'cloud_factor':cf, 'ambient_temp':ta,
            'pv_direct_kw':pv_direct, 'curtailment_kw': surplus_pv-charge_kw,
            'bess_charge_kw':charge_kw, 'bess_discharge_kw':discharge_kw,
            'diesel_fuel_l':fuel_l, 'fuel_cost_usd':cost_usd, 'co2_kg':co2_kg,
            'diesel_site_rated_mw':diesel_site_rated_mw,
            'min_diesel_kw':min_diesel_kw
        })
    sim = pd.DataFrame(rows)
    sim['lcoe_usd_kwh'] = np.where(sim['Mine Load (MW)']>0, sim['fuel_cost_usd']/(sim['Mine Load (MW)']*1000),0.0)
    sim['bess_cycles_eq'] = (sim['bess_discharge_kw']+sim['bess_charge_kw'])/2.0/(bess_usable*1000.0)
    sim['bess_cycles_cum'] = sim['bess_cycles_eq'].cumsum()
    sim['capacity_retention_pct'] = (100.0-0.01*sim['bess_cycles_cum']).clip(lower=70.0)
    return sim, derate_g, f_batt

# -------------------------- PDF Report Function (English, embedded charts) -----------------------------
def _safe_filename(text):
    return "".join(c if c.isalnum() or c in ("_", "-", ".") else "_" for c in str(text))


def _pdf_chart_style():
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 9,
        "axes.titlesize": 11,
        "axes.labelsize": 9,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "axes.edgecolor": "#9CA3AF",
        "axes.linewidth": 0.8,
        "grid.color": "#E5E7EB",
        "grid.linewidth": 0.7,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
    })


def _add_chart_brand(fig):
    _brand_figure_header(fig)


def _save_pdf_chart(fig, tmpdir, name):
    _add_chart_brand(fig)
    path = os.path.join(tmpdir, f"{_safe_filename(name)}.png")
    fig.savefig(path, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def _make_dispatch_chart(sim_df, tmpdir):
    _pdf_chart_style()
    fig, ax = plt.subplots(figsize=(8.6, 4.1))
    x = np.arange(len(sim_df))
    ax.plot(x, sim_df["Mine Load (MW)"], color="#111827", lw=1.8, label="Mine Load")
    ax.plot(x, sim_df["Solar PV (MW)"], color="#0D9488", lw=1.5, label="PV")
    ax.plot(x, sim_df["Diesel Gen (MW)"], color="#B45309", lw=1.5, label="Diesel")
    ax.plot(x, sim_df["BESS Power (MW)"], color="#134E4A", lw=1.3, label="BESS Power")
    ax.set_title("Annual Power Dispatch", color="#1769A6", fontweight="semibold", fontsize=11)
    ax.set_xlabel("Simulation Hour")
    ax.set_ylabel("Power (MW)")
    ax.grid(True, alpha=0.65)
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.16), frameon=False)
    return _save_pdf_chart(fig, tmpdir, "annual_dispatch")


def _make_generation_mix_chart(sim_df, tmpdir):
    _pdf_chart_style()
    day0 = sim_df[sim_df["day"] == 0].copy()
    if day0.empty:
        day0 = sim_df.head(24).copy()
    fig, ax = plt.subplots(figsize=(8.6, 4.1))
    ax.stackplot(
        day0["Hour"],
        day0["Solar PV (MW)"],
        day0["BESS Power (MW)"].clip(lower=0),
        day0["Diesel Gen (MW)"],
        labels=["PV", "BESS Discharge", "Diesel"],
        colors=["#0D9488", "#134E4A", "#B45309"],
        alpha=0.88,
    )
    ax.set_title("Typical Day Generation Mix", color="#1769A6", fontweight="semibold", fontsize=11)
    ax.set_xlabel("Hour")
    ax.set_ylabel("Power (MW)")
    ax.set_xticks(range(0, 24, 3))
    ax.grid(True, axis="y", alpha=0.65)
    ax.legend(ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.16), frameon=False)
    return _save_pdf_chart(fig, tmpdir, "generation_mix")


def _make_bess_chart(sim_df, tmpdir):
    _pdf_chart_style()
    fig, ax1 = plt.subplots(figsize=(8.6, 4.1))
    x = np.arange(len(sim_df))
    ax1.plot(x, sim_df["BESS SOC"] * 100, color="#0D9488", lw=1.7, label="SOC")
    ax1.set_ylabel("SOC (%)", color="#0D9488")
    ax1.set_ylim(0, 100)
    ax1.grid(True, alpha=0.65)
    ax2 = ax1.twinx()
    ax2.plot(x, sim_df["BESS Power (MW)"], color="#B45309", lw=1.2, alpha=0.85, label="BESS Power")
    ax2.set_ylabel("BESS Power (MW)", color="#B45309")
    ax2.axhline(0, color="#6B7280", lw=0.8)
    ax1.set_title("BESS SOC and Power", color="#1769A6", fontweight="semibold", fontsize=11)
    ax1.set_xlabel("Simulation Hour")
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, ncol=2, loc="upper center", bbox_to_anchor=(0.5, -0.16), frameon=False)
    return _save_pdf_chart(fig, tmpdir, "bess_soc_power")


def _make_fuel_chart(
    base_fuel_l, hybrid_fuel_l, fuel_saved_l,
    base_fuel_cost=None, hybrid_fuel_cost=None,
    maintenance_saving=None, annual_net_saving=None,
    tmpdir=None,
):
    """Decision chart: diesel-only vs hybrid, with direct annual savings bars."""
    _pdf_chart_style()
    fig, axes = plt.subplots(1, 2, figsize=(8.8, 4.2), gridspec_kw={"width_ratios": [1.05, 1.0]})
    fig.patch.set_facecolor("#D8EFE9")
    for ax in axes:
        ax.set_facecolor("#D1ECE5")
        ax.grid(True, axis="y", color="#A9D4CC", linewidth=0.7, alpha=0.75)
        ax.set_axisbelow(True)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        for spine in ("left", "bottom"):
            ax.spines[spine].set_color("#8FBFB6")
        ax.tick_params(colors="#47635F", labelsize=8.5)

    labels = ["Diesel Only", "Hybrid System"]
    fuel_values = [base_fuel_l, hybrid_fuel_l]
    bars = axes[0].bar(labels, fuel_values, color=["#B45309", "#0D9488"], width=0.52)
    axes[0].set_title("Annual Diesel Consumption", fontsize=10.5, fontweight="bold", color="#123C46", pad=10)
    axes[0].set_ylabel("Fuel (L/year)", fontsize=9, color="#47635F")
    for bar, value in zip(bars, fuel_values):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{value:,.0f} L",
            ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#123C46"
        )
    axes[0].set_ylim(0, max(fuel_values) * 1.18 if max(fuel_values) > 0 else 1)
    axes[0].text(
        0.5, 0.93,
        f"Fuel saved: {fuel_saved_l:,.0f} L",
        transform=axes[0].transAxes, ha="center", va="top",
        fontsize=9, fontweight="bold", color="#0F766E",
        bbox=dict(boxstyle="round,pad=0.35", fc="#EAF8F4", ec="#9DCDC3", lw=0.8)
    )

    if annual_net_saving is not None:
        saving_labels = ["Fuel Cost\nSaved", "Maintenance\nSaved", "Net Annual\nSaving"]
        fuel_saving_money = max(float(base_fuel_cost or 0.0) - float(hybrid_fuel_cost or 0.0), 0.0)
        maint_saving_money = max(float(maintenance_saving or 0.0), 0.0)
        saving_values = [fuel_saving_money, maint_saving_money, float(annual_net_saving)]
        colors = ["#0D9488", "#14B8A6", "#0F766E"]
    else:
        saving_labels = ["Diesel Saved"]
        saving_values = [float(fuel_saved_l)]
        colors = ["#0F766E"]

    saving_bars = axes[1].bar(saving_labels, saving_values, color=colors, width=0.56)
    axes[1].set_title("Annual Savings for Mine Owner", fontsize=10.5, fontweight="bold", color="#123C46", pad=10)
    axes[1].set_ylabel("USD/year" if annual_net_saving is not None else "L/year", fontsize=9, color="#47635F")
    for bar, value in zip(saving_bars, saving_values):
        if annual_net_saving is not None:
            label = f"${value/1e6:.2f}M" if abs(value) >= 1e6 else f"${value:,.0f}"
        else:
            label = f"{value:,.0f} L"
        axes[1].text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            label,
            ha="center", va="bottom", fontsize=8.3, fontweight="bold", color="#123C46"
        )
    axes[1].set_ylim(0, max(saving_values) * 1.22 if max(saving_values) > 0 else 1)
    fig.tight_layout(pad=1.4)
    if tmpdir is None:
        return fig
    return _save_pdf_chart(fig, tmpdir, "fuel_saving_decision")


def _make_economics_chart(capex_total, net_saving_year, payback, project_irr, npv_val, tmpdir):
    _pdf_chart_style()
    fig, ax = plt.subplots(figsize=(8.6, 3.5))
    fig.patch.set_facecolor("#D8EFE9")
    ax.set_facecolor("#D1ECE5")
    ax.axis("off")
    payback_text = f"{payback:.2f} years" if np.isfinite(payback) else "Not achievable"
    items = [
        ("Total CAPEX", f"${capex_total:,.0f}"),
        ("Annual Net Saving", f"${net_saving_year:,.0f}"),
        ("Simple Payback", payback_text),
        ("Project IRR", f"{project_irr * 100:.2f}%"),
        ("Project NPV", f"${npv_val:,.0f}"),
    ]
    for i, (name, value) in enumerate(items):
        y = 0.84 - i * 0.16
        ax.text(0.03, y, name, fontsize=10, color="#4B5563", va="center")
        ax.text(0.97, y, value, fontsize=12, fontweight="bold", color="#111827", ha="right", va="center")
        ax.plot([0.03, 0.97], [y - 0.06, y - 0.06], color="#9DCDC3", lw=0.8)
    return _save_pdf_chart(fig, tmpdir, "economics")


def _make_alarm_chart(sim_df, soc_emergency_floor, tmpdir):
    _pdf_chart_style()
    min_violations = sim_df[
        (sim_df["Diesel Gen (MW)"] > 0.01)
        & (sim_df["Diesel Gen (MW)"] < sim_df["min_diesel_kw"] / 1000.0)
    ]
    soc_violations = sim_df[sim_df["BESS SOC"] <= soc_emergency_floor]
    fig, ax = plt.subplots(figsize=(8.6, 3.6))
    labels = ["Min-load violations", "Emergency SOC hours"]
    values = [len(min_violations), len(soc_violations)]
    bars = ax.bar(labels, values, color=["#F59E0B", "#DC2626"], width=0.45)
    ax.set_title("Operational Constraint Checks", color="#1769A6", fontweight="semibold", fontsize=11)
    ax.set_ylabel("Hours")
    ax.grid(True, axis="y", alpha=0.65)
    for bar, value in zip(bars, values):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height(), str(value),
                ha="center", va="bottom", fontsize=10)
    ax.set_ylim(0, max(values) * 1.2 if max(values) > 0 else 1)
    return _save_pdf_chart(fig, tmpdir, "alarms")


def build_pdf_report(
    sim_df,
    derate_dict,
    f_batt,
    param_dict,
    fig_bar=None,
    fig_sankey=None,
    fig_gauge_soc=None,
    base_fuel_l=None,
    hybrid_fuel_l=None,
    fuel_saved_l=None,
    fuel_saved_pct=None,
    capex_total=None,
    net_saving_year=None,
    payback=None,
    project_irr=None,
    npv_val=None,
    base_fuel_cost=None,
    hybrid_fuel_cost=None,
    maintenance_saving=None,
    soc_emergency_floor=0.15,
):
    """Build an English PDF report with embedded Matplotlib charts."""
    tmpdir = tempfile.mkdtemp(prefix="mine_pdf_")
    try:
        chart_paths = []
        chart_titles = []
        chart_numbers = []

        def add_plotly_chart(fig, title, number, width=186, height=420):
            if fig is None:
                return False
            try:
                path = os.path.join(tmpdir, f"plotly_{_safe_filename(title)}.png")
                fig.write_image(path, width=width, height=height, scale=2)
                chart_paths.append(path)
                chart_titles.append(title)
                chart_numbers.append(number)
                return True
            except Exception as exc:
                print(f"[WARN] Plotly chart export failed for {title}: {exc}")
                return False

        # Prefer the exact Plotly figures shown on the page. If kaleido is unavailable,
        # fall back to the Matplotlib charts below.
        if not add_plotly_chart(fig_sankey, "Instant Power Flow Sankey Diagram", 4, 1700, 520):
            chart_paths.append(_make_dispatch_chart(sim_df, tmpdir))
            chart_titles.append("Annual Power Dispatch")
            chart_numbers.append(4)

        if not add_plotly_chart(fig_gauge_soc, "BESS SOC and Stored Energy", 5, 1700, 430):
            chart_paths.append(_make_bess_chart(sim_df, tmpdir))
            chart_titles.append("BESS SOC and Power")
            chart_numbers.append(5)

        if not add_plotly_chart(fig_bar, "Typical Day Generation Mix", 6, 1700, 460):
            chart_paths.append(_make_generation_mix_chart(sim_df, tmpdir))
            chart_titles.append("Typical Day Generation Mix")
            chart_numbers.append(6)

        if base_fuel_l is not None and hybrid_fuel_l is not None and fuel_saved_l is not None:
            chart_paths.append(_make_fuel_chart(
                base_fuel_l, hybrid_fuel_l, fuel_saved_l,
                base_fuel_cost=base_fuel_cost,
                hybrid_fuel_cost=hybrid_fuel_cost,
                maintenance_saving=maintenance_saving,
                annual_net_saving=net_saving_year,
                tmpdir=tmpdir,
            ))
            chart_titles.append("Diesel Only vs Hybrid: Annual Savings")
            chart_numbers.append(7)

        if capex_total is not None and net_saving_year is not None and payback is not None:
            chart_paths.append(_make_economics_chart(
                capex_total, net_saving_year, payback, project_irr, npv_val, tmpdir
            ))
            chart_titles.append("Economic Indicators")
            chart_numbers.append(8)

        chart_paths.append(_make_alarm_chart(sim_df, soc_emergency_floor, tmpdir))
        chart_titles.append("Operational Constraint Checks")
        chart_numbers.append(9)

        pdf = FPDF("P", "mm", "A4")
        pdf.set_auto_page_break(auto=True, margin=15)

        def pdf_text(value):
            """Convert common Unicode punctuation to Helvetica Latin-1 safe text."""
            replacements = {
                "\u2014": "-", "\u2013": "-", "\u2018": "'", "\u2019": "'",
                "\u201c": '"', "\u201d": '"', "\u00b7": "-", "\u2022": "-",
                "\u2026": "...", "\u2265": ">=", "\u2264": "<=", "\u00d7": "x",
                "\u00b0": "deg", "\u03bc": "u",
            }
            text = str(value)
            for old, new in replacements.items():
                text = text.replace(old, new)
            return text.encode("latin-1", errors="replace").decode("latin-1")

        # Cover and summary are compactly placed on the first page.
        pdf.add_page()
        logo_path = _brand_logo_path()
        if logo_path is not None:
            pdf.image(str(logo_path), x=15, y=12, w=18, h=18)
        pdf.set_text_color(11, 111, 184)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 7, pdf_text(BRAND_NAME), align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "B", 21)
        pdf.multi_cell(0, 10, pdf_text("High-Altitude Off-Grid Mine Hybrid Power - Final Complete Features"), align="C")
        pdf.ln(2)
        pdf.set_text_color(75, 85, 99)
        pdf.set_font("Helvetica", "", 11)
        pdf.multi_cell(0, 6, pdf_text("Engineering Simulation and Performance Report"), align="C")
        pdf.ln(5)
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.multi_cell(
            0,
            5.5,
            pdf_text(
                "This report summarizes the simulated dispatch, fuel savings, BESS operation, "
                "derating factors, economic indicators, and operational constraint checks."
            ),
            align="C",
        )
        pdf.ln(5)

        def section_title(number, title):
            pdf.set_text_color(23, 105, 166)
            pdf.set_font("Helvetica", "B", 11.5)
            if logo_path is not None:
                pdf.image(str(logo_path), x=15, y=pdf.get_y() + 0.8, w=5.5, h=5.5)
                pdf.set_x(23)
            pdf.cell(0, 7, pdf_text(f"{number}. {BRAND_NAME} · {title}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_text_color(0, 0, 0)
            pdf.ln(1.5)

        def body_line(text, height=5.8):
            pdf.set_font("Helvetica", "", 9.5)
            pdf.cell(0, height, pdf_text(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        # Input parameters
        section_title(1, "Input Parameters")
        for key, value in param_dict.items():
            body_line(f"{key}: {value}")

        # Derating
        pdf.ln(2)
        section_title(2, "Derating Summary")
        derate_lines = [
            f"Genset altitude factor: {derate_dict['f_alt']:.4f}",
            f"Genset temperature factor: {derate_dict['f_temp']:.4f}",
            f"Genset combined factor: {derate_dict['f_total']:.4f}",
            f"BESS low-temperature factor: {f_batt:.4f}",
        ]
        for line in derate_lines:
            body_line(line)

        # Annual summary
        total_fuel_l = float(sim_df["diesel_fuel_l"].sum())
        total_load_mwh = float(sim_df["Mine Load (MW)"].sum())
        total_co2_kg = float(sim_df["co2_kg"].sum())
        pdf.ln(2)
        section_title(3, "Annual Simulation Summary")
        summary_lines = [
            f"Annual mine energy: {total_load_mwh:,.1f} MWh",
            f"Annual diesel consumption: {total_fuel_l:,.0f} L",
            f"Annual CO2 emissions: {total_co2_kg:,.0f} kg",
        ]
        if fuel_saved_l is not None:
            summary_lines.append(f"Annual diesel saved: {fuel_saved_l:,.0f} L")
        if fuel_saved_pct is not None:
            summary_lines.append(f"Diesel saving ratio: {fuel_saved_pct:.2f}%")
        for line in summary_lines:
            body_line(line)

        # Charts: keep each chart with its title, but allow natural page flow.
        for idx, chart_path in enumerate(chart_paths):
            # Reserve enough vertical space for title plus chart.
            if pdf.get_y() > 205:
                pdf.add_page()
            pdf.ln(2)
            section_title(chart_numbers[idx], chart_titles[idx])
            pdf.image(chart_path, x=12, w=186)

        # Conclusions
        if pdf.get_y() > 210:
            pdf.add_page()
        pdf.ln(3)
        section_title(10, "Conclusions")
        pdf.set_font("Helvetica", "", 9.5)
        conclusion = (
            "The simulation evaluates a PV-BESS-diesel hybrid configuration for an off-grid mine. "
            "The BESS is used to absorb surplus PV energy and reduce diesel operation during peak load. "
            "Fuel savings, CO2 reduction, BESS utilization, and economic metrics should be reviewed "
            "together with the operational constraint checks before final engineering design."
        )
        pdf.multi_cell(0, 5.8, pdf_text(conclusion))
        pdf.ln(3)
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.multi_cell(
            0,
            5,
            pdf_text(
                "Disclaimer: This report uses engineering empirical formulas and representative inputs. "
                "Final tender and FEED design should use OEM performance curves, site-specific weather data, "
                "load profiles, and validated equipment ratings."
            ),
        )

        pdf_bytes = bytes(pdf.output())
        buf = io.BytesIO(pdf_bytes)
        buf.seek(0)
        return buf
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# -------------------------- Plotly Helper Functions --------------------------
def _brand_plotly_layout(fig, title=None, height=360, margin=None):
    title_text = f"{title}" if title else BRAND_NAME
    fig.update_layout(
        title=dict(text=title_text, x=0.065, xanchor="left", font=dict(size=12.5, color="#1769A6", family="Inter, Arial")),
        height=height,
        margin=margin or dict(l=12, r=12, t=58, b=42),
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
    )
    logo = _brand_logo_path()
    if logo is not None:
        fig.add_layout_image(dict(
            source=str(logo), xref="paper", yref="paper",
            x=0.008, y=1.018, sizex=0.035, sizey=0.07,
            xanchor="left", yanchor="top", layer="above"
        ))
    return fig


def make_gauge_fig(title, value, vmax, suffix="%", green_end=70, amber_end=90):
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=value,
        number=dict(font=dict(size=22, color=INK), suffix=suffix, valueformat=".1f"),
        gauge=dict(
            shape="angular",
            axis=dict(range=[0, vmax], tickwidth=1),
            bar=dict(color=GREEN_M, thickness=0.35),
            bgcolor="#FFFFFF",
            steps=[
                dict(range=[0, green_end], color="#D9F2EF"),
                dict(range=[green_end, amber_end], color="#FEF3C7"),
                dict(range=[amber_end, vmax], color="#FEE2E2")
            ]
        ),
        title=dict(text=title, font=dict(size=11, color=MUTED))
    ))
    _brand_plotly_layout(fig, title, height=220, margin=dict(l=10, r=10, t=58, b=10))
    return fig

def make_stacked_bar_gen(df_day):
    fig = go.Figure()
    fig.add_trace(go.Bar(x=df_day["Hour"], y=df_day["Solar PV (MW)"], name="PV", marker_color=C_PV))
    fig.add_trace(go.Bar(x=df_day["Hour"], y=df_day["BESS Power (MW)"].clip(lower=0), name="BESS Discharge", marker_color=C_BESS))
    fig.add_trace(go.Bar(x=df_day["Hour"], y=df_day["Diesel Gen (MW)"], name="Diesel Gen", marker_color=C_DIESEL))
    _brand_plotly_layout(fig, "Hourly Generation Break-down (Stacked MW)", height=360)
    fig.update_layout(barmode="stack", hovermode="x unified")
    fig.update_xaxes(title="Hour")
    fig.update_yaxes(title="MW", gridcolor="#EFF2F1")
    return fig

def make_sankey_power(hour_row):
    pv = float(hour_row["Solar PV (MW)"])
    bess = float(hour_row["BESS Power (MW)"])
    diesel = float(hour_row["Diesel Gen (MW)"])
    load = float(hour_row["Mine Load (MW)"])
    bess_discharge = max(bess, 0.0)
    bess_charge = max(-bess, 0.0)

    if bess_charge > 0:
        # PV and Diesel supply the BESS charging node; BESS then supplies load.
        src = [0, 2, 3]
        tgt = [3, 3, 4]
        vals = [pv, diesel, bess_charge]
        labels = ["PV", "BESS-Charge", "Diesel", "BESS-Charge", "Mine Load"]
        node_colors = [C_PV, "#94A3B8", C_DIESEL, "#FCA5A5", C_BESS]
        link_colors = [
            "rgba(37,99,235,0.42)",
            "rgba(239,68,68,0.42)",
            "rgba(248,113,113,0.42)",
        ]
    else:
        # PV, Diesel and BESS discharge directly supply the mine load.
        src = [0, 1, 2]
        tgt = [4, 4, 4]
        vals = [pv, bess_discharge, diesel]
        labels = ["PV", "BESS-Discharge", "Diesel", "BESS-Charge", "Mine Load"]
        node_colors = [C_PV, C_BESS, C_DIESEL, "#FCA5A5", C_BESS]
        link_colors = [
            "rgba(37,99,235,0.42)",
            "rgba(13,148,136,0.42)",
            "rgba(239,68,68,0.42)",
        ]

    fig = go.Figure(go.Sankey(
        node=dict(
            pad=18,
            thickness=16,
            label=labels,
            color=node_colors,
            line=dict(color="rgba(15,23,42,0.28)", width=1),
            customdata=[f"{v:.2f} MW" for v in [pv, bess_discharge, diesel, bess_charge, load]],
            hovertemplate="%{label}<br>%{customdata}<extra></extra>",
        ),
        link=dict(
            source=src,
            target=tgt,
            value=vals,
            color=link_colors,
            label=[f"{value:.2f} MW" for value in vals],
            hovertemplate="%{source.label} → %{target.label}<br>%{value:.2f} MW<extra></extra>",
        )
    ))

    _brand_plotly_layout(fig, "Instant Power Flow Sankey Diagram (MW)", height=420)
    fig.update_layout(
        margin=dict(l=24, r=24, t=58, b=24),
        hovermode="closest",
    )
    return fig


def _hex_to_rgb(hex_color):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _shade(hex_color, factor):
    r, g, b = _hex_to_rgb(hex_color)
    return "#{:02x}{:02x}{:02x}".format(
        max(0, min(255, int(r * factor))),
        max(0, min(255, int(g * factor))),
        max(0, min(255, int(b * factor))),
    )


def _rgba(hex_color, alpha):
    r, g, b = _hex_to_rgb(hex_color)
    return f"rgba({r},{g},{b},{alpha})"


def _arc_points(cx, cy, radius, start_deg, end_deg, steps=90):
    angles = np.linspace(np.radians(start_deg), np.radians(end_deg), steps)
    return cx + radius * np.cos(angles), cy + radius * np.sin(angles)


def _add_extruded_arc(fig, start_deg, end_deg, outer_r, inner_r, depth, color, z=0.0):
    """Create a thick annular sector with top, front and side faces for a real 3D gauge."""
    theta = np.linspace(np.radians(start_deg), np.radians(end_deg), 80)
    xo, yo = outer_r * np.cos(theta), outer_r * np.sin(theta)
    xi, yi = inner_r * np.cos(theta), inner_r * np.sin(theta)
    xb, yb = xo, yo - depth
    xt, yt = xi, yi - depth

    top_x = np.r_[xo, xi[::-1]]
    top_y = np.r_[yo, yi[::-1]]
    fig.add_trace(go.Scatter(
        x=top_x, y=top_y, fill="toself", mode="lines",
        line=dict(color=_shade(color, 1.12), width=1),
        fillcolor=color, hoverinfo="skip", showlegend=False,
    ))
    front_x = np.r_[xo, xo[::-1]]
    front_y = np.r_[yo, yb[::-1]]
    fig.add_trace(go.Scatter(
        x=front_x, y=front_y, fill="toself", mode="lines",
        line=dict(color=_shade(color, 0.72), width=1),
        fillcolor=_shade(color, 0.72), hoverinfo="skip", showlegend=False,
    ))
    inner_x = np.r_[xi, xi[::-1]]
    inner_y = np.r_[yi, yt[::-1]]
    fig.add_trace(go.Scatter(
        x=inner_x, y=inner_y, fill="toself", mode="lines",
        line=dict(color=_shade(color, 0.82), width=1),
        fillcolor=_shade(color, 0.82), hoverinfo="skip", showlegend=False,
    ))
    for idx in (0, -1):
        side_x = [xo[idx], xi[idx], xt[idx], xb[idx]]
        side_y = [yo[idx], yi[idx], yt[idx], yb[idx]]
        fig.add_trace(go.Scatter(
            x=side_x, y=side_y, fill="toself", mode="lines",
            line=dict(color=_shade(color, 0.62), width=1),
            fillcolor=_shade(color, 0.62), hoverinfo="skip", showlegend=False,
        ))


def _add_raised_arc(fig, start_deg, end_deg, outer_r, inner_r, color, depth=0.035):
    """Raised convex arc: shadow below, darker side wall, bright top face."""
    theta = np.linspace(np.radians(start_deg), np.radians(end_deg), 90)
    xo, yo = outer_r * np.cos(theta), outer_r * np.sin(theta)
    xi, yi = inner_r * np.cos(theta), inner_r * np.sin(theta)

    # Soft offset shadow, not a deep recessed wall.
    fig.add_trace(go.Scatter(
        x=np.r_[xo + 0.025, (xi + 0.025)[::-1]],
        y=np.r_[yo - depth, (yi - depth)[::-1]],
        fill="toself", mode="lines", line=dict(width=0),
        fillcolor="rgba(15,23,42,0.13)", hoverinfo="skip", showlegend=False,
    ))

    # Narrow lower/outer side gives the ring a raised edge.
    fig.add_trace(go.Scatter(
        x=np.r_[xo, xo[::-1]], y=np.r_[yo, (yo - depth)[::-1]],
        fill="toself", mode="lines", line=dict(width=0),
        fillcolor=_shade(color, 0.72), hoverinfo="skip", showlegend=False,
    ))
    fig.add_trace(go.Scatter(
        x=np.r_[xi, xi[::-1]], y=np.r_[yi, (yi - depth)[::-1]],
        fill="toself", mode="lines", line=dict(width=0),
        fillcolor=_shade(color, 0.82), hoverinfo="skip", showlegend=False,
    ))

    # Convex-looking top surface with a subtle radial gradient.
    fig.add_trace(go.Scatter(
        x=np.r_[xo, xi[::-1]], y=np.r_[yo, yi[::-1]],
        fill="toself", mode="lines", line=dict(color=_shade(color, 1.08), width=1.2),
        fillcolor=color, hoverinfo="skip", showlegend=False,
    ))
    hx, hy = _arc_points(0, 0, (outer_r + inner_r) / 2 + 0.025, start_deg, end_deg, 80)
    fig.add_trace(go.Scatter(
        x=hx, y=hy, mode="lines",
        line=dict(color="rgba(255,255,255,0.58)", width=2.2),
        hoverinfo="skip", showlegend=False,
    ))


def _make_3d_soc_figure(soc):
    fig = go.Figure()
    segments = [
        (180, 153, "#FECACA"),
        (153, 108, "#FDE68A"),
        (108, 13.5, "#BBF7D0"),
        (13.5, 0, "#DBEAFE"),
    ]
    for a0, a1, color in segments:
        _add_raised_arc(fig, a0, a1, 1.02, 0.78, color, 0.032)

    end_angle = 180 - 180 * min(100.0, max(0.0, soc)) / 100.0
    _add_raised_arc(fig, 180, end_angle, 0.93, 0.79, "#0D9488", 0.045)

    # Tick labels and emergency threshold.
    for tick in range(0, 101, 20):
        ang = np.radians(180 - 180 * tick / 100)
        x1, y1 = 1.055 * np.cos(ang), 1.055 * np.sin(ang)
        x2, y2 = 1.105 * np.cos(ang), 1.105 * np.sin(ang)
        fig.add_trace(go.Scatter(
            x=[x1, x2], y=[y1, y2], mode="lines",
            line=dict(color="#64748B", width=1.4), hoverinfo="skip", showlegend=False,
        ))
        fig.add_annotation(
            x=1.18 * np.cos(ang), y=1.18 * np.sin(ang), text=str(tick),
            showarrow=False, font=dict(size=11, color="#475569"),
            xanchor="center", yanchor="middle",
        )
    th = np.radians(180 - 180 * 15 / 100)
    fig.add_trace(go.Scatter(
        x=[0.72 * np.cos(th), 1.03 * np.cos(th)],
        y=[0.72 * np.sin(th), 1.03 * np.sin(th)],
        mode="lines", line=dict(color="#DC2626", width=4),
        hoverinfo="skip", showlegend=False,
    ))
    fig.add_annotation(
        x=0, y=0.18, text=f"{soc:.1f}%", showarrow=False,
        font=dict(size=30, color="#0F172A", family="Inter, Arial", weight=700),
    )
    fig.update_xaxes(range=[-1.35, 1.35], visible=False, zeroline=False)
    fig.update_yaxes(range=[-0.38, 1.38], visible=False, zeroline=False)
    fig.update_layout(
        height=308, margin=dict(l=8, r=8, t=42, b=10),
        paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF",
        title=dict(text="BESS SOC", x=0.5, xanchor="center", font=dict(size=15, color="#374151")),
    )
    return fig


def _make_3d_balance_figure(labels, values, colors, title):
    # Keep the familiar flat vertical bar chart. The labels are always visible.
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=labels,
        y=values,
        marker_color=colors,
        marker_line=dict(color="rgba(15,23,42,0.28)", width=1.2),
        marker_pattern=dict(shape="/", size=7, spacing=4, solidity=0.18),
        text=[f"{v:.2f}" for v in values],
        textposition="outside",
        textfont=dict(size=12, color="#0F172A"),
        cliponaxis=False,
        hovertemplate="%{x}: %{y:.2f} MW<extra></extra>",
        showlegend=False,
    ))
    fig.update_layout(
        title=dict(text=title, x=0.02, xanchor="left", font=dict(size=13, color="#1769A6")),
        height=308,
        margin=dict(l=42, r=18, t=42, b=54),
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#F8FAFC",
        uniformtext_minsize=11,
        uniformtext_mode="show",
        bargap=0.48,
        xaxis=dict(
            title="",
            tickfont=dict(size=11, color="#475569"),
            showgrid=False,
            linecolor="#CBD5E1",
            zeroline=False,
        ),
        yaxis=dict(
            title="MW",
            range=[0, max(6.0, max(values) * 1.22)],
            gridcolor="#E2E8F0",
            zeroline=True,
            zerolinecolor="#94A3B8",
            tickfont=dict(size=10, color="#64748B"),
        ),
    )
    return fig


def make_live_demo_figure(sim_df, selected_idx, max_points=240, animate=False, frame_indices=None):
    """Interactive engineering demo with optional Plotly animation frames."""
    selected_idx = int(np.clip(selected_idx, 0, len(sim_df) - 1))
    row = sim_df.iloc[selected_idx]
    start = max(0, selected_idx - max_points + 1)
    window = sim_df.iloc[start:selected_idx + 1].copy()
    if frame_indices is None:
        frame_indices = list(range(start, selected_idx + 1))

    pv = float(row["Solar PV (MW)"])
    diesel = float(row["Diesel Gen (MW)"])
    bess = float(row["BESS Power (MW)"])
    load = float(row["Mine Load (MW)"])
    soc = float(row["BESS SOC"]) * 100.0
    fuel = float(row["Diesel L/h"])

    fig = go.Figure()

    # Rolling power area chart: gradient fills, soft shadows and glossy strokes.
    series_specs = [
        ("PV", window["Solar PV (MW)"], "#0D9488", "solid", 2.8),
        ("Diesel", window["Diesel Gen (MW)"], "#B45309", "solid", 2.8),
        ("BESS Power", window["BESS Power (MW)"], "#134E4A", "dot", 3.0),
        ("Mine Load", window["Mine Load (MW)"], "#0F172A", "solid", 3.6),
    ]
    for name, values, color, dash, width in series_specs:
        if name in ("PV", "Diesel"):
            fig.add_trace(go.Scatter(
                x=window.index, y=values, name=name,
                mode="lines", fill="tozeroy",
                line=dict(color=color, width=width),
                fillcolor=_rgba(color, 0.18),
                hovertemplate=f"{name}: %{{y:.2f}} MW<extra></extra>"
            ))
            # Lower translucent band creates a soft gradient-like depth.
            fig.add_trace(go.Scatter(
                x=window.index, y=values, name=f"{name} gradient",
                mode="lines", fill="tozeroy",
                line=dict(width=0),
                fillcolor=_rgba(color, 0.055),
                showlegend=False, hoverinfo="skip"
            ))
        else:
            fig.add_trace(go.Scatter(
                x=window.index, y=values, name=name,
                mode="lines",
                line=dict(color=color, width=width, dash=dash),
                hovertemplate=f"{name}: %{{y:.2f}} MW<extra></extra>"
            ))
        fig.add_trace(go.Scatter(
            x=window.index, y=values - 0.045, name=f"{name} shadow",
            mode="lines", showlegend=False, hoverinfo="skip",
            line=dict(color="rgba(15,23,42,0.16)", width=width + 2.6, dash=dash),
            opacity=0.45
        ))
        fig.add_trace(go.Scatter(
            x=window.index, y=values, name=f"{name} highlight",
            mode="lines", showlegend=False, hoverinfo="skip",
            line=dict(color="rgba(255,255,255,0.42)", width=max(1, width * 0.32), dash=dash),
        ))

    # Current operating point with a halo and raised marker.
    fig.add_trace(go.Scatter(
        x=[selected_idx], y=[load], mode="markers", name="Current Point",
        marker=dict(size=22, color="rgba(239,68,68,0.22)", line=dict(width=0)),
        hoverinfo="skip", showlegend=False
    ))
    fig.add_trace(go.Scatter(
        x=[selected_idx], y=[load], mode="markers", name="Current Point",
        marker=dict(size=13, color="#EF4444", line=dict(color="white", width=2.5)),
        hovertemplate=f"Current: {load:.2f} MW<extra></extra>"
    ))

    _brand_plotly_layout(
        fig,
        "Rolling Dispatch Window",
        height=630,
        margin=dict(l=12, r=12, t=62, b=78),
    )
    fig.update_layout(
        legend=dict(orientation="h", yanchor="top", y=-0.18, xanchor="center", x=0.5),
        hovermode="x unified",
        xaxis_title="Simulation Hour",
        yaxis_title="Power (MW)",
    )
    fig.update_xaxes(showgrid=False, zeroline=True, zerolinecolor="#94A3B8", zerolinewidth=1.4)
    fig.update_yaxes(gridcolor="#E2E8F0", gridwidth=1.1, zeroline=False)
    fig.update_layout(
        plot_bgcolor="rgba(248,250,252,0.72)",
        paper_bgcolor="#FFFFFF",
        hoverlabel=dict(bgcolor="rgba(15,23,42,0.92)", bordercolor="#0F172A", font_color="#FFFFFF"),
    )

    # Real extruded 3D SOC gauge.
    soc_fig = _make_3d_soc_figure(soc)

    # Compact energy balance: sources versus load. Charging is shown as a separate sink.
    balance_fig = go.Figure()
    if bess >= 0:
        balance_labels = ["PV", "Diesel", "BESS Discharge", "Mine Load"]
        balance_values = [pv, diesel, bess, load]
        balance_colors = ["#0D9488", "#B45309", "#134E4A", "#111827"]
        balance_title = "Instant Supply vs Mine Load"
    else:
        balance_labels = ["PV", "Diesel", "BESS Charge", "Mine Load"]
        balance_values = [pv, diesel, -bess, load]
        balance_colors = ["#0D9488", "#B45309", "#60A5FA", "#111827"]
        balance_title = "Instant Supply, Charging and Mine Load"
    balance_fig = _make_3d_balance_figure(
        balance_labels, balance_values, balance_colors, balance_title
    )

    metrics = {
        "pv": pv,
        "diesel": diesel,
        "bess": bess,
        "load": load,
        "soc": soc,
        "fuel": fuel,
        "day": int(row["day"]) + 1,
        "hour": int(row["Hour"]),
    }

    if animate:
        # Plotly frames keep playback inside the chart and avoid Streamlit reloads.
        frames = []
        for idx in frame_indices:
            fr_row = sim_df.iloc[idx]
            fr_start = max(0, idx - max_points + 1)
            fr_window = sim_df.iloc[fr_start:idx + 1]
            fr_load = float(fr_row["Mine Load (MW)"])
            frames.append(go.Frame(
                name=str(idx),
                data=[
                    go.Scatter(x=fr_window.index, y=fr_window["Solar PV (MW)"]),
                    go.Scatter(x=fr_window.index, y=fr_window["Diesel Gen (MW)"]),
                    go.Scatter(x=fr_window.index, y=fr_window["BESS Power (MW)"]),
                    go.Scatter(x=fr_window.index, y=fr_window["Mine Load (MW)"]),
                    go.Scatter(x=[idx], y=[fr_load]),
                ],
                traces=[0, 1, 2, 3, 4],
            ))
        fig.frames = frames
        fig.update_layout(
            sliders=[{
                "active": max(0, len(frames) - 1),
                "x": 0.02,
                "y": -0.30,
                "len": 0.96,
                "steps": [
                    {"args": [[str(i)], {"mode": "immediate", "frame": {"duration": 0, "redraw": True}}],
                     "label": str(i), "method": "animate"}
                    for i in frame_indices
                ],
            }],
        )

    return fig, soc_fig, balance_fig, metrics

# -------------------------- Brand assets and shared styles -----------------
BRAND_NAME = "China YANGTONG consulting"
BRAND_BLUE = "#0B6FB8"
BRAND_BLUE_DARK = "#075985"
BRAND_TEAL = "#4FB8C7"
BRAND_LOGO_CANDIDATES = [
    Path(__file__).resolve().parent / "yangtong_logo.png",
    Path(__file__).resolve().parent / "YT.jpg",
    Path.cwd() / "yangtong_logo.png",
    Path.cwd() / "YT.jpg",
    Path(r"C:\Users\Carol-GTI\Desktop\mine_sim\yangtong_logo.png"),
    Path(r"C:\Users\Carol-GTI\Desktop\mine_sim\YT.jpg"),
]

def _brand_logo_path():
    return next((p for p in BRAND_LOGO_CANDIDATES if p.exists()), None)

def _brand_logo_data_uri():
    logo_path = _brand_logo_path()
    if logo_path is None:
        return ""
    try:
        img = Image.open(logo_path).convert("RGBA")
        # The source has a very faint full-canvas alpha layer. Use a visible-color
        # threshold so the circular mark is actually cropped and fills its container.
        alpha = img.getchannel("A")
        bbox = alpha.point(lambda v: 255 if v > 120 else 0).getbbox()
        if bbox:
            img = img.crop(bbox)
        img.thumbnail((384, 384), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    except Exception:
        try:
            encoded = base64.b64encode(logo_path.read_bytes()).decode("ascii")
            suffix = ".jpg" if logo_path.suffix.lower() in {".jpg", ".jpeg"} else ".png"
            mime = "image/jpeg" if suffix == ".jpg" else "image/png"
            return f"data:{mime};base64,{encoded}"
        except Exception:
            return ""

BRAND_LOGO_URI = _brand_logo_data_uri()

def _brand_logo_image(fig, x=0.985, y=0.985, width=0.055, height=0.11, xanchor="right", yanchor="top"):
    logo_path = _brand_logo_path()
    if logo_path is None:
        return
    fig.figimage(
        Image.open(logo_path).convert("RGBA"),
        xo=0,
        yo=0,
        width=int(fig.get_figwidth() * fig.dpi * width),
        height=int(fig.get_figheight() * fig.dpi * height),
        alpha=0.96,
    )

def _brand_figure_header(fig, title=None, x=0.02, y=0.975):
    text = f"{BRAND_NAME} · {title}" if title else BRAND_NAME
    logo_path = _brand_logo_path()
    if logo_path is not None:
        try:
            img = Image.open(logo_path).convert("RGBA")
            target_h = max(28, int(fig.get_figheight() * fig.dpi * 0.055))
            target_w = int(target_h * img.width / img.height)
            fig.figimage(img, xo=int(fig.get_figwidth() * fig.dpi * x),
                         yo=int(fig.get_figheight() * fig.dpi * y) - target_h,
                         width=target_w, height=target_h, alpha=0.96)
            text_x = x + (target_w / fig.get_figwidth() / fig.dpi) + 0.012
        except Exception:
            text_x = x
    else:
        text_x = x
    fig.text(
        text_x, y, text,
        ha="left", va="top",
        fontsize=10.5, fontweight="semibold", color="#1769A6",
    )

def brand_header_html(compact=False):
    logo = f'<img src="{BRAND_LOGO_URI}" alt="China YANGTONG consulting logo" />' if BRAND_LOGO_URI else ""
    size = "compact" if compact else "full"
    return f"""
    <div class="brand-header brand-{size}">
      <div class="brand-mark">{logo}</div>
      <div class="brand-text">
        <div class="brand-company">{BRAND_NAME}</div>
        <div class="brand-title">High-Altitude Off-Grid Mine Hybrid Power — Final Complete Features</div>
      </div>
    </div>
    """

def brand_section_title(title):
    logo = f'<img src="{BRAND_LOGO_URI}" alt="China YANGTONG consulting logo" />' if BRAND_LOGO_URI else ""
    return f"""
    <div class="brand-section-title">
      <span class="brand-section-logo">{logo}</span>
      <span class="brand-section-bar"></span>
      <span>{BRAND_NAME} · {title}</span>
    </div>
    """

# -------------------------- Streamlit UI CSS -------------------------------
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap');
html, body, [data-testid="stAppViewContainer"] {
    font-family: 'Inter', 'Helvetica Neue', 'Segoe UI', Arial, sans-serif;
    -webkit-font-smoothing: antialiased;
}
.stApp {
    background:
        radial-gradient(circle at 12% 0%, rgba(37,99,235,0.055), transparent 30%),
        radial-gradient(circle at 92% 8%, rgba(15,118,110,0.045), transparent 28%),
        #F6F8FB;
}
[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top:1.4rem; padding-bottom:2.5rem; max-width:1480px; }
.eyebrow { font-size:10.5px; font-weight:650; letter-spacing:0.12em; text-transform:uppercase; color:#2478B8; margin-bottom:8px; }
.page-title { font-size:25px; font-weight:800; letter-spacing:-0.02em; color:#172033; margin:0 0 7px 0; }
.page-sub { font-size:13px; color:#6B7280; margin-bottom:12px; }
.rule { height:1px; background:linear-gradient(90deg,rgba(11,111,184,.55) 0%,rgba(79,184,199,.42) 42%,transparent 100%); margin:16px 0; }
.brand-header { display:flex; align-items:center; gap:14px; padding:14px 18px; border:1px solid rgba(11,111,184,.14); border-radius:16px; background:linear-gradient(135deg,rgba(255,255,255,.98),rgba(239,249,253,.92)); box-shadow:0 10px 28px rgba(7,89,133,.07); margin:0 0 16px 0; }
.brand-header.brand-compact { padding:10px 14px; border-radius:14px; gap:10px; }
.brand-mark { flex:0 0 auto; width:58px; height:58px; border-radius:50%; background:#fff; display:flex; align-items:center; justify-content:center; box-shadow:0 5px 16px rgba(11,111,184,.14); overflow:hidden; }
.brand-compact .brand-mark { width:42px; height:42px; }
.brand-mark img { width:100%; height:100%; object-fit:contain; display:block; }
.brand-company { font-size:12px; font-weight:700; letter-spacing:.07em; text-transform:uppercase; color:#246B9E; margin-bottom:3px; }
.brand-title { font-size:23px; line-height:1.22; font-weight:800; letter-spacing:-.018em; color:#172033; }
.brand-compact .brand-title { font-size:17px; }
.brand-section-title { display:flex; align-items:center; gap:8px; margin:16px 0 9px; font-size:14.5px; font-weight:800; color:#172033; letter-spacing:.005em; }
.brand-section-logo { flex:0 0 auto; width:26px; height:26px; border-radius:50%; background:#fff; box-shadow:0 3px 9px rgba(11,111,184,.13); display:flex; align-items:center; justify-content:center; overflow:hidden; }
.brand-section-logo img { width:100%; height:100%; object-fit:contain; display:block; }
.brand-section-bar { display:inline-block; width:3px; height:17px; border-radius:999px; background:linear-gradient(180deg,#1769A6,#4FB8C7); }
[data-testid="stHeading"] h1, [data-testid="stHeading"] h2, [data-testid="stHeading"] h3 { color:#172033 !important; font-weight:800 !important; letter-spacing:-0.015em !important; }
[data-testid="stHeading"] h1 { font-size:24px !important; }
[data-testid="stHeading"] h2 { font-size:18px !important; }
.demo-card {
    border:1px solid rgba(15,23,42,0.08);
    border-radius:18px;
    padding:16px 18px;
    background:linear-gradient(145deg,rgba(255,255,255,0.98),rgba(248,250,252,0.92));
    box-shadow:0 12px 28px rgba(15,23,42,0.07), inset 0 1px 0 rgba(255,255,255,0.95);
    margin-bottom:12px;
}
.demo-label { font-size:11px; font-weight:700; letter-spacing:0.08em; text-transform:uppercase; color:#64748B; }
.demo-value { font-size:25px; font-weight:800; color:#111827; line-height:1.15; margin-top:4px; white-space:nowrap; }
.demo-unit { font-size:12px; font-weight:600; color:#64748B; margin-left:5px; }
.demo-dot { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:7px; box-shadow:0 0 0 4px rgba(13,148,136,0.12); }
</style>
""", unsafe_allow_html=True)

# 页面标题，写在 set_page_config 之后
st.markdown(brand_header_html(), unsafe_allow_html=True)
st.markdown('<div class="eyebrow">Simulation Report: Diesel Saving Analysis</div>', unsafe_allow_html=True)

# -------------------------- Sidebar Inputs --------------------------------
with st.sidebar:
    st.markdown("**Site Conditions (South-America / Africa High-Altitude Mine)**")
    altitude = st.number_input("Site altitude (m a.s.l.)", 0, 5500, 4500, 100)
    t_amb = st.number_input("Annual mean ambient temperature (°C)", -30.0, 30.0, -2.0, 0.5)
    t_min = st.number_input("Design minimum temperature (°C)", -40.0, 10.0, -25.0, 1.0)
    soiling = st.number_input("PV soiling / dust loss (%)", 0.0, 20.0, 4.0, 0.5)
    snow_loss = st.number_input("PV snow / cover loss (%)", 0.0, 20.0, 3.0, 0.5)
    st.markdown("**Equipment Parameters**")
    pv_kwp = st.number_input("PV nameplate (kWp)", 100, 50000, 4500, 100)
    diesel_rated = st.number_input("Genset nameplate (MW)", 1.0, 50.0, 6.0, 0.5)
    aspiration = st.selectbox("Genset aspiration type", ["Turbocharged", "Naturally aspirated"])
    min_diesel_load_pct = st.number_input("Minimum stable genset loading (%)", 20, 80, 30, 2)
    bess_mwh = st.number_input("BESS nameplate energy (MWh)", 1.0, 200.0, 8.0, 0.5)
    bess_mw = st.number_input("BESS converter rating (MW)", 0.5, 50.0, 2.0, 0.5)
    soc_emergency_floor = st.number_input("BESS emergency reserve SOC floor (%)",10,30,15,2)/100.0
    soc_abs_floor = 0.10
    soc_hi = st.number_input("SOC upper charge limit (%)",50,98,95,5)/100.0
    st.markdown("**Fuel & Economics**")
    fuel_price = st.number_input("Diesel delivered price (USD / L)",0.0,10.0,1.35,0.01)
    sfc = st.number_input("Base specific fuel consumption (L / kWh)",0.10,0.45,0.23,0.01)
    pv_capex = st.number_input("PV capex (USD / kWp)",100,3000,780,20)
    bess_capex = st.number_input("BESS capex (USD / kWh)",50,1200,300,10)
    bos_pct = st.number_input("BOS / EPC / EMS (% of equipment)",0,60,22,1)
    om_pct = st.number_input("Fixed O&M (% of capex per year)",0.0,10.0,2.2,0.1)
    maint_saving = st.number_input("Genset maintenance saving (USD / MWh displaced)",0.0,120.0,9.0,1.0)
    life_yrs = st.number_input("Project life (years)",5,30,15,1)
    discount = st.number_input("Discount rate (%)",0.0,30.0,9.0,0.5)/100
    fuel_esc = st.number_input("Fuel price escalation (% / year)",0.0,15.0,2.5,0.5)/100
    st.markdown("**Simulation Control**")
    peak_load = st.number_input('Peak mine load (MW)',1.0,30.0,5.6,0.1)
    days_sim = st.number_input("Simulation days",1,365,365,1)

# -------------------------- Run Simulation -------------------------------
sim_df, derate_out, f_batt_out = simulate_year(
    pv_kwp=pv_kwp,
    bess_mwh=bess_mwh,
    bess_mw=bess_mw,
    diesel_rated=diesel_rated,
    alt=altitude,
    t_amb=t_amb,
    t_min=t_min,
    soiling=soiling,
    snow=snow_loss,
    sfc=sfc,
    fuel_price=fuel_price,
    peak_load=peak_load,
    days=days_sim,
    seed=42,
    aspiration=aspiration,
    min_diesel_load_pct=min_diesel_load_pct,
    soc_emergency_floor=soc_emergency_floor,
    soc_absolute_floor=soc_abs_floor,
    soc_hi=soc_hi
)
param_export = {
    "altitude(m)": altitude,
    "aspiration": aspiration,
    "pv_kwp(kWp)": pv_kwp,
    "diesel_rated(MW)": diesel_rated,
    "bess_mwh(MWh)": bess_mwh,
    "bess_mw(MW)": bess_mw,
    "peak_load(MW)": peak_load,
    "min_diesel_load_pct(%)": min_diesel_load_pct,
    "soc_emergency_floor": soc_emergency_floor,
    "fuel_price(USD/L)": fuel_price,
    "sim_days": days_sim
}

# -------------------------- Calculate Economics ---------------------------
total_load_mwh = sim_df["Mine Load (MW)"].sum()
hybrid_fuel_l = sim_df["diesel_fuel_l"].sum()
base_fuel_l = (sim_df["Mine Load (MW)"]*1000.0*sfc).sum()
fuel_saved_l = base_fuel_l-hybrid_fuel_l
fuel_saved_pct = 100.0*fuel_saved_l/base_fuel_l if base_fuel_l>1e-3 else 0.0
capex_equip = pv_kwp*pv_capex + bess_mwh*1000*bess_capex
capex_total = capex_equip*(1+bos_pct/100)
om_year = capex_total*om_pct/100
fuel_saving_year = (fuel_saved_l/days_sim)*365*fuel_price
diesel_displaced = max(total_load_mwh-sim_df["Diesel Gen (MW)"].sum(), 0.0)
maint_saving_year = (diesel_displaced/days_sim)*365*maint_saving
net_saving_year = fuel_saving_year + maint_saving_year-om_year
payback = capex_total/net_saving_year if net_saving_year>0 else float('nan')

def irr(cashflows):
    def npv(r):
        return sum(cf / ((1+r)**i) for i,cf in enumerate(cashflows))
    lo, hi =-0.90,2.0
    f_lo = npv(lo)
    if f_lo*npv(hi)>0:
        return float("nan")
    for _ in range(200):
        mid = (lo+hi)/2
        f_mid = npv(mid)
        if f_lo*f_mid <=0:
            hi=mid
        else:
            lo,f_lo = mid,f_mid
    return (lo+hi)/2

cashflows = [-capex_total]
for t in range(1,int(life_yrs)+1):
    esc = (1+fuel_esc)**(t-1)
    cashflows.append((fuel_saving_year+maint_saving_year)*esc-om_year)
npv_val = sum(cf / ((1+discount)**i) for i,cf in enumerate(cashflows))
project_irr = irr(cashflows)

# -------------------------- Prepare chart objects for PDF & UI ----------------------------
show_day_idx =0
df_day = sim_df[sim_df['day']==show_day_idx].copy().reset_index(drop=True)
cur_hour =12
row_hour = df_day.loc[df_day["Hour"]==cur_hour].iloc[0]
fig_bar = make_stacked_bar_gen(df_day)
fig_sankey = make_sankey_power(row_hour)
soc_val = float(row_hour["BESS SOC"])*100
fig_gauge_soc = make_gauge_fig("BESS SOC", soc_val,100,suffix="%",green_end=70,amber_end=90)

# -------------------------- Export Buttons Top ----------------------------
st.markdown('<div class="eyebrow">China YANGTONG consulting · Engineering Simulation · South-America / Africa Mine</div>', unsafe_allow_html=True)
st.markdown('<div class="page-title">Hybrid PV + BESS + Diesel Off-Grid Mine Power System</div>', unsafe_allow_html=True)
st.markdown(f'<div class="page-sub">Site altitude {altitude:.0f} m, genset total derate factor: {derate_out["f_total"]:.3f}</div>', unsafe_allow_html=True)
st.markdown('<div class="rule"></div>', unsafe_allow_html=True)
col_exp1, col_exp2 = st.columns(2)
with col_exp1:
    csv_buf = io.BytesIO()
    sim_df.to_csv(csv_buf, index=False, encoding='utf-8')
    csv_buf.seek(0)
    st.download_button(label="📥 Download Hourly CSV Simulation Data",
                       data=csv_buf,
                       file_name="mine_hybrid_simulation.csv",
                       mime="text/csv")

# -------------------------- 7 Main Tabs ------------------------------------
tab_live, tab_topology, tab_dispatch, tab_battery, tab_altitude, tab_compare, tab_alarm, tab_econ = st.tabs([
    "Live Dispatch Demo",
    "System Topology & Sankey",
    "Hourly Dispatch (Charts & Gauges)",
    "BESS Performance",
    "Altitude-Temperature Derating",
    "System Comparison",
    "Alarms & Compliance",
    "Investment & Economics"
])
with tab_live:
    st.markdown(brand_section_title("Interactive Dispatch Simulation"), unsafe_allow_html=True)
    st.caption("Pure browser playback: KPI cards, rolling curve, SOC and energy balance update locally without Streamlit reruns.")

    demo_days = st.slider(
        "Simulation window (days)",
        min_value=1,
        max_value=min(14, int(days_sim)),
        value=min(3, int(days_sim)),
        step=1,
        help="Only the selected number of days is shown in the interactive timeline."
    )
    demo_end = min(len(sim_df), int(demo_days * 24))
    demo_max = max(0, demo_end - 1)

    demo_source = sim_df.iloc[:demo_end].copy()
    numeric_cols = [
        "day", "Hour", "Mine Load (MW)", "Solar PV (MW)",
        "BESS Power (MW)", "BESS SOC", "Diesel Gen (MW)", "Diesel L/h"
    ]
    for col in numeric_cols:
        demo_source[col] = pd.to_numeric(demo_source[col], errors="coerce").fillna(0.0)

    demo_data = []
    for i, r in enumerate(demo_source.to_dict("records")):
        demo_data.append({
            "hour": i,
            "day": int(r["day"]) + 1,
            "clock": int(r["Hour"]),
            "pv": float(r["Solar PV (MW)"]),
            "diesel": float(r["Diesel Gen (MW)"]),
            "bess": float(r["BESS Power (MW)"]),
            "load": float(r["Mine Load (MW)"]),
            "soc": float(r["BESS SOC"]) * 100.0,
            "fuel": float(r["Diesel L/h"]),
        })

    demo_json = json.dumps(demo_data, ensure_ascii=False)
    demo_html = f"""
    <div id="mine-live-demo">
      <div class="live-controls">
        <button id="live-play" class="live-primary">▶ Play</button>
        <button id="live-pause">⏸ Pause</button>
        <button id="live-restart">↺ Restart</button>
        <label class="live-speed">Speed
          <select id="live-speed">
            <option value="120">0.12 s/h</option>
            <option value="80" selected>0.08 s/h</option>
            <option value="50">0.05 s/h</option>
            <option value="30">0.03 s/h</option>
            <option value="15">0.015 s/h</option>
          </select>
        </label>
        <span id="live-status" class="live-status">Paused</span>
      </div>
      <input id="live-range" type="range" min="0" max="{demo_max}" value="0" step="1" />
      <div id="live-hour" class="live-hour">Day 1 · Hour 0</div>
      <div class="live-kpis">
        <div class="demo-card"><div class="demo-label"><span class="demo-dot" style="background:#111827"></span>Mine Load</div><div class="demo-value"><span id="kpi-load">0.00</span><span class="demo-unit">MW</span></div></div>
        <div class="demo-card"><div class="demo-label"><span class="demo-dot" style="background:#0D9488"></span>PV Output</div><div class="demo-value"><span id="kpi-pv">0.00</span><span class="demo-unit">MW</span></div></div>
        <div class="demo-card"><div class="demo-label"><span class="demo-dot" style="background:#B45309"></span>Diesel</div><div class="demo-value"><span id="kpi-diesel">0.00</span><span class="demo-unit">MW</span></div></div>
        <div class="demo-card"><div class="demo-label"><span class="demo-dot" style="background:#134E4A"></span>BESS Power</div><div class="demo-value"><span id="kpi-bess">0.00</span><span class="demo-unit">MW</span></div></div>
        <div class="demo-card"><div class="demo-label"><span class="demo-dot" style="background:#2563EB"></span>SOC</div><div class="demo-value"><span id="kpi-soc">0.00</span><span class="demo-unit">%</span></div></div>
        <div class="demo-card"><div class="demo-label"><span class="demo-dot" style="background:#DC2626"></span>Fuel Rate</div><div class="demo-value"><span id="kpi-fuel">0.00</span><span class="demo-unit">L/h</span></div></div>
      </div>
      <div class="live-grid">
        <div id="live-rolling" class="live-chart"></div>
        <div class="live-right">
          <div id="live-soc" class="live-chart-small"></div>
          <div id="live-balance" class="live-chart-small"></div>
        </div>
      </div>
    </div>
    <script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
    <script>
    (function () {{
      const DATA = {demo_json};
      const WINDOW = 120;
      let idx = 0;
      let timer = null;

      const fmt = (v, d=2) => Number(v).toFixed(d);
      const rollingTrace = (name, color, fill, dash, width) => ({{
        x: [], y: [], name, mode: 'lines', fill: fill ? 'tozeroy' : 'none',
        line: {{color, width: width || 2.6, dash: dash || 'solid'}},
        fillcolor: fill ? color.replace(')', ',0.22)').replace('rgb', 'rgba') : undefined,
        hovertemplate: name + ': %{{y:.2f}} MW<extra></extra>'
      }});
      const rollingShadow = (name, color, dash, width) => ({{
        x: [], y: [], name: name + ' shadow', mode: 'lines', showlegend: false, hoverinfo: 'skip',
        line: {{color: 'rgba(15,23,42,0.18)', width: (width || 2.6) + 2.4, dash: dash || 'solid'}},
        opacity: 0.55
      }});

      const rollingLayout = {{
        autosize: true,
        title: {{text: 'Rolling Dispatch Window', x: 0.02, xanchor: 'left'}},
        height: 630, margin: {{l: 54, r: 18, t: 58, b: 86}},
        paper_bgcolor: '#FFFFFF', plot_bgcolor: '#F8FAFC',
        legend: {{orientation: 'h', yanchor: 'top', y: -0.22, xanchor: 'center', x: 0.5}},
        hovermode: 'x unified', xaxis: {{title: 'Simulation Hour', showgrid: false, linecolor: '#CBD5E1'}},
        yaxis: {{title: 'Power (MW)', gridcolor: '#E2E8F0', gridwidth: 1.2}}
      }};

      const socLayout = {{
        autosize: true,
        title: {{text: 'BESS SOC', x: 0.5, xanchor: 'center', font: {{size: 15, color: '#374151'}}}},
        height: 308, margin: {{l: 8, r: 8, t: 42, b: 10}}, paper_bgcolor: '#FFFFFF',
        xaxis: {{visible: false, range: [-1.35, 1.35]}},
        yaxis: {{visible: false, range: [-0.38, 1.38]}}
      }};

      const balanceLayout = {{
        autosize: true,
        title: {{text: 'Instant Supply vs Mine Load', x: 0.02, xanchor: 'left'}},
        height: 308, margin: {{l: 42, r: 18, t: 42, b: 54}},
        paper_bgcolor: '#FFFFFF', plot_bgcolor: '#F8FAFC',
        uniformtext: {{minsize: 11, mode: 'show'}},
        bargap: .48, showlegend: false,
        xaxis: {{title: '', tickfont: {{size: 11, color: '#475569'}}, showgrid: false, linecolor: '#CBD5E1', zeroline: false}},
        yaxis: {{title: 'MW', gridcolor: '#E2E8F0', zeroline: true, zerolinecolor: '#94A3B8', tickfont: {{size: 10, color: '#64748B'}}}}
      }};

      function arcPoints(cx, cy, r, a0, a1, n=70) {{
        const pts = [];
        for (let i=0; i<=n; i++) {{
          const a = a0 + (a1-a0)*i/n;
          pts.push([cx + r*Math.cos(a), cy + r*Math.sin(a)]);
        }}
        return pts;
      }}

      function shadeHex(hex, factor) {{
        const n = parseInt(hex.slice(1), 16);
        const r = Math.min(255, Math.round(((n>>16)&255)*factor));
        const g = Math.min(255, Math.round(((n>>8)&255)*factor));
        const b = Math.min(255, Math.round((n&255)*factor));
        return 'rgb('+r+','+g+','+b+')';
      }}

      function arcTrace(a0, a1, ro, ri, depth, color) {{
        const theta = [];
        for (let i=0; i<=80; i++) theta.push(a0 + (a1-a0)*i/80);
        const xo = theta.map(a => ro*Math.cos(a));
        const yo = theta.map(a => ro*Math.sin(a));
        const xi = theta.map(a => ri*Math.cos(a));
        const yi = theta.map(a => ri*Math.sin(a));
        const shadowX = xo.map(v=>v+.025).concat(xi.map(v=>v+.025).reverse());
        const shadowY = yo.map(v=>v-depth).concat(yi.map(v=>v-depth).reverse());
        const outerX = xo.concat(xo.slice().reverse());
        const outerY = yo.concat(yo.map(v => v-depth).reverse());
        const innerX = xi.concat(xi.slice().reverse());
        const innerY = yi.concat(yi.map(v => v-depth).reverse());
        const topX = xo.concat(xi.slice().reverse());
        const topY = yo.concat(yi.slice().reverse());
        const hi = arcPoints(0,0,(ro+ri)/2+.025,a0,a1);
        return [
          {{type:'scatter', x:shadowX, y:shadowY, fill:'toself', mode:'lines', line:{{width:0}}, fillcolor:'rgba(15,23,42,.13)', hoverinfo:'skip', showlegend:false}},
          {{type:'scatter', x:outerX, y:outerY, fill:'toself', mode:'lines', line:{{width:0}}, fillcolor:shadeHex(color,.72), hoverinfo:'skip', showlegend:false}},
          {{type:'scatter', x:innerX, y:innerY, fill:'toself', mode:'lines', line:{{width:0}}, fillcolor:shadeHex(color,.82), hoverinfo:'skip', showlegend:false}},
          {{type:'scatter', x:topX, y:topY, fill:'toself', mode:'lines', line:{{color:shadeHex(color,1.08), width:1.2}}, fillcolor:color, hoverinfo:'skip', showlegend:false}},
          {{type:'scatter', x:hi.map(p=>p[0]), y:hi.map(p=>p[1]), mode:'lines', line:{{color:'rgba(255,255,255,.58)', width:2.2}}, hoverinfo:'skip', showlegend:false}}
        ];
      }}

      function socTrace(value) {{
        const rad = d => d*Math.PI/180;
        const end = 180 - 180*Math.max(0, Math.min(100, value))/100;
        let traces = [];
        [[180,153,'#FECACA'],[153,108,'#FDE68A'],[108,13.5,'#BBF7D0'],[13.5,0,'#DBEAFE']].forEach(s => {{
          traces = traces.concat(arcTrace(rad(s[0]), rad(s[1]), 1.02, .78, .032, s[2]));
        }});
        traces = traces.concat(arcTrace(rad(180), rad(end), .93, .79, .045, '#0D9488'));
        for (let t=0; t<=100; t+=20) {{
          const a = rad(180-180*t/100);
          traces.push({{type:'scatter', x:[1.055*Math.cos(a),1.105*Math.cos(a)], y:[1.055*Math.sin(a),1.105*Math.sin(a)], mode:'lines', line:{{color:'#64748B',width:1.4}}, hoverinfo:'skip', showlegend:false}});
          traces.push({{type:'scatter', x:[1.18*Math.cos(a)], y:[1.18*Math.sin(a)], mode:'text', text:[String(t)], textfont:{{size:11,color:'#475569'}}, hoverinfo:'skip', showlegend:false}});
        }}
        const th = rad(153);
        traces.push({{type:'scatter', x:[.72*Math.cos(th),1.03*Math.cos(th)], y:[.72*Math.sin(th),1.03*Math.sin(th)], mode:'lines', line:{{color:'#DC2626',width:4}}, hoverinfo:'skip', showlegend:false}});
        traces.push({{type:'scatter', x:[0], y:[.18], mode:'text', text:[value.toFixed(1)+'%'], textfont:{{size:30,color:'#0F172A'}}, hoverinfo:'skip', showlegend:false}});
        return traces;
      }}

      function balanceTrace(d) {{
        const discharging = d.bess >= 0;
        const labels = discharging
          ? ['PV','Diesel','BESS Discharge','Mine Load']
          : ['PV','Diesel','BESS Charge','Mine Load'];
        const values = discharging
          ? [d.pv, d.diesel, d.bess, d.load]
          : [d.pv, d.diesel, -d.bess, d.load];
        const colors = discharging
          ? ['#0D9488','#B45309','#134E4A','#111827']
          : ['#0D9488','#B45309','#60A5FA','#111827'];
        return [{{
          type:'bar',
          x:labels,
          y:values,
          marker:{{
            color:colors,
            line:{{color:'rgba(15,23,42,.28)', width:1.2}},
            pattern:{{shape:'/', size:7, spacing:4, solidity:.18}}
          }},
          text:values.map(v=>v.toFixed(2)),
          textposition:'outside',
          textfont:{{size:12,color:'#0F172A'}},
          cliponaxis:false,
          hovertemplate:'%{{x}}: %{{y:.2f}} MW<extra></extra>',
          showlegend:false
        }}];
      }}

      function balanceLayoutFor(d) {{
        const discharging = d.bess >= 0;
        const values = discharging
          ? [d.pv, d.diesel, d.bess, d.load]
          : [d.pv, d.diesel, -d.bess, d.load];
        return Object.assign({{}}, balanceLayout, {{
          yaxis: {{
            title:'MW',
            range:[0, Math.max(6, ...values)*1.22],
            gridcolor:'#E2E8F0',
            zeroline:true,
            zerolinecolor:'#94A3B8',
            tickfont:{{size:10,color:'#64748B'}}
          }}
        }});
      }}

      function update() {{
        const d = DATA[idx];
        const start = Math.max(0, idx - WINDOW + 1);
        const win = DATA.slice(start, idx + 1);
        const xs = win.map(x => x.hour);
        const pv = win.map(x => x.pv), diesel = win.map(x => x.diesel), bess = win.map(x => x.bess), load = win.map(x => x.load);
        const traceSpecs = [
          ['PV','rgb(13,148,136)',true,'solid',2.8,pv],
          ['Diesel','rgb(180,83,9)',true,'solid',2.8,diesel],
          ['BESS Power','rgb(19,78,74)',false,'dot',3.0,bess],
          ['Mine Load','rgb(15,23,42)',false,'solid',3.6,load]
        ];
        const traces = [];
        traceSpecs.forEach(([name,color,fill,dash,width,values]) => {{
          traces.push(Object.assign(rollingShadow(name,color,dash,width), {{x:xs, y:values.map(v=>v-.045)}}));
          traces.push(Object.assign(rollingTrace(name,color,fill,dash,width), {{x:xs, y:values}}));
          traces.push({{x:xs, y:values, mode:'lines', name:name+' highlight', showlegend:false, hoverinfo:'skip', line:{{color:'rgba(255,255,255,.42)', width:Math.max(1,width*.32), dash}}}});
        }});
        traces.push({{x:[idx], y:[d.load], mode:'markers', name:'Current Point Halo', marker:{{size:22,color:'rgba(239,68,68,.22)'}}, hoverinfo:'skip', showlegend:false}});
        traces.push({{x:[idx], y:[d.load], mode:'markers', name:'Current Point', marker:{{size:13,color:'#EF4444',line:{{color:'white',width:2.5}}}}}});
        const config = {{displaylogo: false, responsive: true, autosizable: true}};
        Plotly.react('live-rolling', traces, rollingLayout, config);
        Plotly.react('live-soc', socTrace(d.soc), socLayout, config, {{animate: false}})
          .then(() => {{
            const node = document.querySelector('#live-soc .annotation');
            if (node) node.textContent = Number(d.soc).toFixed(1) + '%';
          }});
        Plotly.react('live-balance', balanceTrace(d), balanceLayoutFor(d), config, {{animate: false}});
        setTimeout(() => {{
          Plotly.Plots.resize('live-rolling');
          Plotly.Plots.resize('live-soc');
          Plotly.Plots.resize('live-balance');
        }}, 60);

        document.getElementById('kpi-load').textContent = fmt(d.load);
        document.getElementById('kpi-pv').textContent = fmt(d.pv);
        document.getElementById('kpi-diesel').textContent = fmt(d.diesel);
        document.getElementById('kpi-bess').textContent = fmt(d.bess);
        document.getElementById('kpi-soc').textContent = fmt(d.soc, 1);
        document.getElementById('kpi-fuel').textContent = fmt(d.fuel);
        document.getElementById('live-hour').textContent = `Day ${{d.day}} · Hour ${{d.clock}}`;
        document.getElementById('live-range').value = idx;
      }}

      function stop() {{
        if (timer) {{ clearInterval(timer); timer = null; }}
        document.getElementById('live-status').textContent = 'Paused';
      }}
      function play() {{
        stop();
        if (idx >= DATA.length - 1) idx = 0;
        document.getElementById('live-status').textContent = 'Playing';
        const ms = Number(document.getElementById('live-speed').value);
        timer = setInterval(() => {{
          if (idx >= DATA.length - 1) {{ stop(); return; }}
          idx += 1;
          update();
        }}, ms);
      }}
      document.getElementById('live-play').addEventListener('click', play);
      document.getElementById('live-pause').addEventListener('click', stop);
      document.getElementById('live-restart').addEventListener('click', () => {{ stop(); idx = 0; update(); }});
      document.getElementById('live-range').addEventListener('input', e => {{ stop(); idx = Number(e.target.value); update(); }});
      document.getElementById('live-speed').addEventListener('change', () => {{ if (timer) play(); }});
      update();
    }})();
    </script>
    <style>
      .live-controls {{display:flex; gap:10px; align-items:center; margin:10px 0 12px; flex-wrap:wrap;}}
      .live-controls button {{border:1px solid #CBD5E1; background:#fff; border-radius:10px; padding:8px 16px; font-weight:700; cursor:pointer;}}
      .live-primary {{background:#BE123C !important; color:#fff !important; border-color:#BE123C !important;}}
      .live-speed {{font-size:13px; color:#475569; display:flex; gap:6px; align-items:center;}}
      .live-speed select {{border:1px solid #CBD5E1; border-radius:8px; padding:6px;}}
      .live-status {{color:#64748B; font-size:13px;}}
      #live-range {{width:100%; accent-color:#BE123C; margin:8px 0;}}
      .live-hour {{font-weight:800; color:#111827; margin-bottom:10px;}}
      .live-kpis {{display:grid; grid-template-columns:repeat(6,1fr); gap:10px; margin-bottom:12px;}}
      .live-grid {{display:grid; grid-template-columns:minmax(0,1.35fr) minmax(0,1fr); gap:14px; align-items:stretch;}}
      .live-right {{display:grid; grid-template-rows:minmax(0,1fr) minmax(0,1fr); gap:14px; min-width:0;}}
      .live-chart, .live-chart-small {{background:#fff; border-radius:14px; box-shadow:0 10px 28px rgba(15,23,42,.08); overflow:hidden; width:100%; min-width:0;}}
      #live-rolling {{height:630px;}}
      #live-soc, #live-balance {{height:308px;}}
      @media(max-width:1100px) {{.live-kpis{{grid-template-columns:repeat(3,1fr)}} .live-grid{{grid-template-columns:1fr}}}}
    </style>
    </div>
    """
    st.components.v1.html(demo_html, height=1510, scrolling=True)

with tab_topology:
    st.markdown(brand_section_title('Instant Power Flow — Sankey Diagram'), unsafe_allow_html=True)
    st.plotly_chart(fig_sankey, width="stretch")
    st.info(f"Snapshot at hour {cur_hour}, day {show_day_idx+1}. Sankey width = power magnitude MW.")
with tab_dispatch:
    st.markdown(brand_section_title('Hourly Generation Stacked Bar Chart'), unsafe_allow_html=True)
    _brand_plotly_layout(fig_bar, "Hourly Generation Break-down (Stacked MW)", height=340, margin=dict(l=10, r=10, t=64, b=10))
    st.plotly_chart(fig_bar, width="stretch")
    st.markdown(brand_section_title("Real-Time Engineering Gauges (Compact Side-by-Side Layout)"), unsafe_allow_html=True)
    g_col1, g_col2, g_col3 = st.columns([1, 1, 1])
    with g_col1:
        st.plotly_chart(fig_gauge_soc, width="stretch")
    with g_col2:
        diesel_mw_now = float(row_hour["Diesel Gen (MW)"])
        site_rated = row_hour["diesel_site_rated_mw"]
        load_pct = (diesel_mw_now / site_rated) * 100 if site_rated > 1e-3 else 0
        fig_g_diesel_load = make_gauge_fig(
            "Genset Load %",
            load_pct,
            100,
            suffix="%",
            green_end=40,
            amber_end=85
        )
        st.plotly_chart(fig_g_diesel_load, width="stretch")
    with g_col3:
        pv_mw_now = float(row_hour["Solar PV (MW)"])
        peak_pv_mw = pv_kwp / 1000.0
        pv_util = (pv_mw_now / peak_pv_mw) * 100 if peak_pv_mw > 0 else 0
        fig_g_pv = make_gauge_fig(
            "PV Utilization %",
            pv_util,
            100,
            suffix="%",
            green_end=60,
            amber_end=85
        )
        st.plotly_chart(fig_g_pv, width="stretch")
with tab_battery:
    st.markdown(brand_section_title('BESS Simulation Result'), unsafe_allow_html=True)
    chart_df = df_day[["Hour", "BESS SOC", "BESS Power (MW)"]].set_index("Hour")
    st.line_chart(chart_df, height=300)
    st.markdown(f"""
    - Emergency SOC reserve floor: {soc_emergency_floor*100:.1f}% (normal dispatch will NOT use this zone, fault contingency only)
    - Absolute hard SOC floor: {soc_abs_floor*100:.1f}%
    - BESS temperature-corrected usable capacity: {bess_mwh * f_batt_out:.2f} MWh
    """)
with tab_altitude:
    st.markdown(brand_section_title('Genset Altitude & Temperature Derating Calculation'), unsafe_allow_html=True)
    st.write(f"Genset altitude factor f_alt = **{derate_out['f_alt']:.4f}**")
    st.write(f"Genset temperature factor f_temp = **{derate_out['f_temp']:.4f}**")
    st.write(f"Genset combined total derate factor f_total = **{derate_out['f_total']:.4f}**")
    st.write(f"BESS low-temperature derate factor = **{f_batt_out:.4f}**")
    st.write(f"Nameplate genset: {diesel_rated:.2f} MW → Site-corrected available: {diesel_rated * derate_out['f_total']:.2f} MW")
    st.markdown("""
**Derating formula reference:**
1. Genset:
- Turbocharged: >1000 m:-4% per 1000 m, floor limit = 0.60
- Naturally aspirated: >1000 m:-7% per 1000 m, floor limit = 0.50
- Temperature: above 25C reference,-1.5% per +5C; no positive over-rating for cold.
2. PV: altitude irradiance gain + cell temperature coefficient + soiling + snow + inverter altitude derating.
3. BESS: low ambient temperature derate of usable capacity.
""")
with tab_compare:
    st.markdown(brand_section_title('Diesel Only vs Hybrid — Annual Savings'), unsafe_allow_html=True)
    fuel_cost_saving = max(base_fuel_l - hybrid_fuel_l, 0.0) * fuel_price
    comp_df = pd.DataFrame({
        "Scenario": ["Diesel Only Fuel Cost", "Hybrid Fuel Cost", "Fuel Cost Saved", "Maintenance Saved", "Net Annual Saving"],
        "Annual USD": [
            base_fuel_l * fuel_price,
            hybrid_fuel_l * fuel_price,
            fuel_cost_saving,
            maint_saving_year,
            net_saving_year,
        ],
        "Category": ["Cost", "Cost", "Saving", "Saving", "Saving"],
    })
    fig_comp = px.bar(
        comp_df,
        x="Scenario",
        y="Annual USD",
        color="Category",
        text_auto="$.0f",
        title=f"{BRAND_NAME} — Annual Cost and Savings Comparison"
    )
    fig_comp.update_traces(marker_color=["#B45309", "#0D9488"])
    _brand_plotly_layout(fig_comp, "Annual Cost and Savings Comparison", height=420, margin=dict(l=10,r=10,t=64,b=10))
    fig_comp.update_layout(showlegend=False, yaxis_title="USD / year")
    st.plotly_chart(fig_comp)
    fuel_saved_pct = fuel_saved_l / base_fuel_l * 100
    st.markdown(f"""
    - **Diesel-only fuel cost:** ${base_fuel_l * fuel_price:,.0f}/year
    - **Hybrid fuel cost:** ${hybrid_fuel_l * fuel_price:,.0f}/year
    - **Fuel cost saved:** ${fuel_cost_saving:,.0f}/year
    - **Maintenance saved:** ${maint_saving_year:,.0f}/year
    - **Net annual saving:** ${net_saving_year:,.0f}/year
    - **Diesel saved:** {fuel_saved_l:,.0f} L/year ({fuel_saved_pct:.1f}%)
    """)
    st.divider()
    st.markdown(brand_section_title('BESS Energy & SOC Gauge'), unsafe_allow_html=True)
    soc_val = None
    energy_mwh = None
    # 使用仿真参数 bess_mwh（不要写死数字，复用侧边栏输入）
    BESS_RATED_MWH = bess_mwh
    try:
        if "sim_df" in globals() and not sim_df.empty:
            latest = sim_df.iloc[-1]
            soc_val = float(latest["BESS SOC"])*100
            energy_mwh = soc_val / 100 * BESS_RATED_MWH
    except Exception as e:
        st.warning(f"读取电池数据异常：{e}")
    # SOC 圆形仪表盘
    if soc_val is not None:
        fig_gauge = go.Figure(go.Indicator(
            mode="gauge+number",
            value=soc_val,
            domain={"x": [0, 1], "y": [0, 1]},
            title={"text": "BESS SOC (%)"},
            gauge={
                "axis": {"range": [0, 100]},
                "bar": {"color": "#3498db"},
                "steps": [
                    {"range": [0, 30], "color": "#e74c3c"},
                    {"range": [30, 80], "color": "#f39c12"},
                    {"range": [80, 100], "color": "#2ecc71"}
                ]
            }
        ))
        _brand_plotly_layout(fig_gauge, "BESS SOC (%)", height=320, margin=dict(l=10,r=10,t=64,b=10))
        st.plotly_chart(fig_gauge)
    else:
        st.info("未能读取 SOC")
    if energy_mwh is not None:
        st.metric("BESS Stored Energy", f"{energy_mwh:.3f} MWh")
    st.divider()
with tab_alarm:
    st.markdown(brand_section_title('System Alarm Summary (engineering hard constraints check)'), unsafe_allow_html=True)
    min_load_violation = sim_df[(sim_df["Diesel Gen (MW)"]>0.01) & (sim_df["Diesel Gen (MW)"] < sim_df["min_diesel_kw"]/1000.0)]
    soc_emerg_violation = sim_df[sim_df["BESS SOC"] <= soc_emergency_floor]
    st.write(f"⚠️ Genset min-stable-load violation count: {len(min_load_violation)} hours")
    st.write(f"🚨 BESS SOC drop into emergency reserve zone count: {len(soc_emerg_violation)} hours")
    if len(min_load_violation)>0:
        st.dataframe(min_load_violation[["day","Hour","Diesel Gen (MW)","BESS SOC"]].head(12))
with tab_econ:
    st.markdown(brand_section_title('Investment & Economic Calculation'), unsafe_allow_html=True)
    st.write(f"Total CAPEX (equip + BOS EPC): ${capex_total:,.0f}")
    st.write(f"Annual net saving: ${net_saving_year:,.0f}")
    if np.isfinite(payback):
        st.write(f"Simple payback period: {payback:.2f} years")
    else:
        st.write("Simple payback period: Payback not achievable (negative saving)")
    st.write(f"Project IRR: {project_irr*100:.2f} %")
    st.write(f"Project NPV: ${npv_val:,.0f}")
    st.markdown("---")
    st.markdown(brand_section_title('🎬 Simulation MP4 Animation (Browser-Direct Download)'), unsafe_allow_html=True)
    col_v1, col_v2, col_v3 = st.columns(3)
    with col_v1:
        anim_render_days = st.number_input("Render days(max 14)", min_value=1, max_value=14, value=7, help="Only render first N days to avoid long waiting")
    with col_v2:
        anim_step = st.number_input("Sample step(hour)", min_value=1, max_value=12, value=6, help="Larger → fewer frames,faster")
    with col_v3:
        anim_fps = st.number_input("Video fps", min_value=2, max_value=15, value=8)
    if st.button("🔨 Render MP4 Animation"):
        with st.spinner("Rendering frames, please wait… limited to first %d days" % anim_render_days):
            @st.cache_data(show_spinner=False, max_entries=4)
            def _cached_render_animation(days, step_hours, fps):
                return generate_offgrid_animation_bytes(
                    sim_df,
                    render_days=int(days),
                    step=int(step_hours),
                    fps=int(fps)
                )

            mp4_data = _cached_render_animation(
                int(anim_render_days),
                int(anim_step),
                int(anim_fps)
            )
        if mp4_data is not None:
            st.success("✅ Render complete, click below button download MP4")
            st.download_button(
                label="📥 Download simulation.mp4",
                data=mp4_data,
                file_name="mine_offgrid_animation.mp4",
                mime="video/mp4"
            )
        else:
            st.error("❌ Not enough simulation data for animation!")

    #====新增：分步汇总视频按钮开始====
    st.markdown("---")
    if st.button("🎬 Generate Step-by-Step Summary Video"):
        with st.spinner("Rendering step-by-step summary video (title→bar→gauge) …"):
            latest_row = sim_df.iloc[-1]
            soc_now = float(latest_row["BESS SOC"]) * 100
            summary_mp4_bytes = generate_step_summary_video(
                base_fuel_l=base_fuel_l,
                hybrid_fuel_l=hybrid_fuel_l,
                fuel_saved_l=fuel_saved_l,
                soc_val=soc_now,
                bess_rated_mwh=bess_mwh,
                fps=12,
                total_duration=12,
                fuel_price=fuel_price,
                maintenance_saving=maint_saving_year,
                net_saving_year=net_saving_year
            )
        st.success("✅ Summary step-video render done!")
        st.download_button(
            label="📥 Download Summary Step Video MP4",
            data=summary_mp4_bytes,
            file_name="summary_step_by_step.mp4",
            mime="video/mp4"
        )
    #====新增：分步汇总视频按钮结束====
    st.markdown("---")
    st.info("Generating English PDF report with embedded engineering charts...")
    with st.spinner("Building PDF report..."):
        print("===== Start building PDF =====")
        pdf_bytes = build_pdf_report(
            sim_df=sim_df,
            derate_dict=derate_out,
            f_batt=f_batt_out,
            param_dict=param_export,
            fig_bar=fig_bar,
            fig_sankey=fig_sankey,
            fig_gauge_soc=fig_gauge_soc,
            base_fuel_l=base_fuel_l,
            hybrid_fuel_l=hybrid_fuel_l,
            fuel_saved_l=fuel_saved_l,
            fuel_saved_pct=fuel_saved_pct,
            capex_total=capex_total,
            net_saving_year=net_saving_year,
            payback=payback,
            project_irr=project_irr,
            npv_val=npv_val,
            base_fuel_cost=base_fuel_l * fuel_price,
            hybrid_fuel_cost=hybrid_fuel_l * fuel_price,
            maintenance_saving=maint_saving_year,
            soc_emergency_floor=soc_emergency_floor,
        )
        print("===== PDF built successfully =====")

# ========== 完整动画按需生成；落盘并记录路径，避免下载时重新渲染 ==========
if "full_demo_path" not in st.session_state:
    st.session_state.full_demo_path = None
if "full_demo_name" not in st.session_state:
    st.session_state.full_demo_name = "mine_offgrid_animation.mp4"

if st.button("🎬 Generate Full Demo MP4", key="full_demo_render"):
    progress_bar = st.progress(0.0, text="Preparing demo frames...")

    def _update_progress(value, text):
        progress_bar.progress(min(1.0, max(0.0, float(value))), text=text)

    try:
        with st.spinner("Rendering full demo animation..."):
            mp4_buf = generate_offgrid_animation_bytes(
                sim_df,
                render_days=7,
                step=6,
                fps=8,
                min_duration=12.0,
                progress_callback=_update_progress,
                economics={
                    "capex": capex_total,
                    "annual_save": net_saving_year,
                    "payback": payback,
                    "irr": project_irr,
                    "npv": npv_val,
                },
                savings={
                    "base_fuel_l": base_fuel_l,
                    "hybrid_fuel_l": hybrid_fuel_l,
                    "fuel_saved_l": fuel_saved_l,
                    "fuel_price": fuel_price,
                    "maintenance_saving": maint_saving_year,
                    "net_saving_year": net_saving_year,
                }
            )
        if mp4_buf is not None:
            # 持久化到固定缓存文件；点击下载时只读取文件，不再调用渲染函数。
            demo_dir = Path(tempfile.gettempdir()) / "mine_sim_demo"
            demo_dir.mkdir(parents=True, exist_ok=True)
            demo_path = demo_dir / "mine_offgrid_animation.mp4"
            demo_path.write_bytes(mp4_buf)
            st.session_state.full_demo_path = str(demo_path)
            st.session_state.full_demo_name = "mine_offgrid_animation.mp4"
            progress_bar.progress(1.0, text="Render complete")
            st.success("✅ Full demo animation is ready.")
        else:
            st.error("Not enough simulation data for animation.")
    except Exception as exc:
        st.error(f"Animation generation failed: {exc}")
    finally:
        progress_bar.empty()

demo_path = st.session_state.get("full_demo_path")
if demo_path and Path(demo_path).exists():
    with open(demo_path, "rb") as demo_file:
        st.download_button(
            label="🎬 Download Full Demo MP4",
            data=demo_file.read(),
            file_name=st.session_state.full_demo_name,
            mime="video/mp4",
            key="download_full_demo_mp4"
        )
else:
    st.caption("Generate the MP4 first, then download it.")

# PDF下载按钮
st.download_button(
    label="📄 Generate Client PDF Engineering Report (English, charts embedded)",
    data=pdf_bytes,
    file_name="mine_hybrid_engineering_report_english.pdf",
    mime="application/pdf"
)
st.markdown("""
<div style="margin-top:30px;font-size:11px;color:#9CA3AF;border-top:1px solid #D8DEDB;padding-top:12px;">
Disclaimer: Simulation uses engineering empirical derating and SFC formulas. For real tender / FEED project, replace with equipment OEM official performance data sheet.
</div>
""", unsafe_allow_html=True)
