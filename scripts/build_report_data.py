#!/usr/bin/env python3
"""Aggregate raw discovery inputs into a normalized report_data.json.

This script is part of the agent-usage-report Skill ("我用 Agent 干了啥").
It performs ONLY deterministic computation and validation:

- validates the curated input assembled by the Agent (owner, period, agents,
  projects, narrative, optional session timestamps);
- derives the period label (e.g. 2026Q2 or 202604-202606);
- computes headline stats (agent count, project count, session total, top agent);
- computes fun stats from optional session timestamps (night owl / weekend
  warrior / busiest month / longest streak), purely from timestamps.

It never reads agent sessions or project content itself; the Agent supplies
the curated facts. It never scores, ranks against others, or makes any
evaluative judgment.

Usage:
    python3 build_report_data.py report_input.json -o report_data.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = "1.0"
SKILL_NAME = "agent-usage-report"
SKILL_VERSION_FALLBACK = "0.2.15"  # 仅在 SKILL.md 读取失败时兜底


def skill_version() -> str:
    """Single source of truth: the version field in SKILL.md frontmatter."""
    try:
        head = (Path(__file__).resolve().parent.parent / "SKILL.md").read_text(
            encoding="utf-8"
        ).splitlines()[:20]
    except OSError:
        return SKILL_VERSION_FALLBACK
    for line in head:
        m = re.match(r'^version:\s*"?([0-9][\w.\-]*)"?\s*$', line.strip())
        if m:
            return m.group(1)
    return SKILL_VERSION_FALLBACK


# Icon mapping removed - using default emoji in render_report.py


def parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} 必须是 YYYY-MM-DD 格式的日期，收到: {value!r}")


def parse_timestamp(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        # Unqualified times are local. Convert each instant separately so historical
        # daylight-saving offsets are respected even when building months later.
        return datetime.fromisoformat(text).astimezone()
    except (ValueError, OverflowError, OSError):
        raise ValueError(f"session_timestamps 中的时间戳无法解析: {value!r}")


def period_timestamps(row: Dict[str, Any], start: date, end: date) -> List[datetime]:
    """Filter on local calendar days, not the source offset's date."""
    parsed = (parse_timestamp(str(raw)) for raw in row.get("session_timestamps") or [])
    return [ts for ts in parsed if start <= ts.date() <= end]


def period_label(start: date, end: date) -> str:
    """Derive YYYYQn when the range matches a calendar quarter, else YYYYMM-YYYYMM."""
    quarters = [(1, 3, "Q1"), (4, 6, "Q2"), (7, 9, "Q3"), (10, 12, "Q4")]
    if start.year == end.year:
        for first, last, tag in quarters:
            if (start.month, start.day) == (first, 1) and (end.month, end.day) == (last, _last_day(end.year, last)):
                return f"{start.year}{tag}"
    return f"{start.strftime('%Y%m')}-{end.strftime('%Y%m')}"


def _last_day(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - date(year, month, 1)).days


def period_noun(start: date, end: date) -> str:
    """Human noun for the reviewed range: 本月 / 本季 / 今年 / 这段时间.

    Used for section titles (e.g. 「本季总结」) so a monthly or yearly review
    never shows a hardcoded 「本季」.
    """
    if (
        start.year == end.year
        and start.month == end.month
        and start.day == 1
        and end.day == _last_day(end.year, end.month)
    ):
        return "本月"
    if period_label(start, end).endswith(("Q1", "Q2", "Q3", "Q4")):
        return "本季"
    if (start.month, start.day) == (1, 1) and (end.month, end.day) == (12, 31) and start.year == end.year:
        return "今年"
    return "这段时间"


def generate_agent_tags(agent: Dict[str, Any], agent_timestamps: List[datetime]) -> List[str]:
    """Generate fun tags for an agent based on usage patterns (text only, no emoji)."""
    tags = []
    session_count = agent.get("session_count") or 0
    
    # Frequency-based tags
    if session_count > 200:
        tags.append("劳模")
    elif session_count >= 100:
        tags.append("常驻")
    elif session_count < 50 and session_count > 0:
        tags.append("偶尔串场")
    
    # Active days check for "一日游"
    if agent.get("first_seen") and agent.get("last_seen"):
        try:
            first = parse_date(agent["first_seen"], "first_seen")
            last = parse_date(agent["last_seen"], "last_seen")
            days = (last - first).days + 1
            if days <= 2:
                tags.append("一日游")
        except ValueError:
            pass
    
    # Time-based tags (only if agent has own session_timestamps)
    if agent_timestamps:
        night = sum(1 for ts in agent_timestamps if ts.hour >= 23 or ts.hour < 5)
        morning = sum(1 for ts in agent_timestamps if 5 <= ts.hour < 7)
        late_night = sum(1 for ts in agent_timestamps if 2 <= ts.hour < 5)
        total = len(agent_timestamps)
        
        if total > 0:
            if night / total > 0.3:
                tags.append("夜猫子搭档")
            if morning / total > 0.3:
                tags.append("晨间咖啡伴侣")
            if late_night > 0:
                tags.append("深夜救场王")
    
    # Project-based tags (based on note keywords)
    note = (agent.get("note") or "").lower()
    if any(kw in note for kw in ["修复", "debug", "fix", "bug"]):
        tags.append("修Bug专家")
    if any(kw in note for kw in ["readme", "文档", "documentation"]):
        tags.append("文档担当")
    if "连续" in note or "冲刺" in note:
        tags.append("冲刺助攻")
    
    return tags


def generate_project_badges(project: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Generate achievement badges for a project based on activity patterns (text only, no emoji)."""
    badges = []
    session_count = project.get("session_count") or 0
    active_days = project.get("active_days") or 0
    ai_tools = project.get("ai_tools") or []
    
    # Speed-based badges
    if active_days == 1:
        badges.append({"text": "速通成就", "level": "epic"})
    elif active_days <= 3:
        badges.append({"text": "疾跑模式", "level": "rare"})
    elif active_days > 30:
        badges.append({"text": "慢工出细活", "level": ""})
    
    # Intensity-based badges
    if session_count > 0 and active_days > 0:
        density = session_count / active_days
        if density > 20:
            badges.append({"text": "火力全开", "level": "epic"})
        elif active_days >= 7 and density >= 1:
            badges.append({"text": "持久战", "level": "rare"})
        elif session_count < 20 and active_days <= 3:
            badges.append({"text": "狙击手", "level": ""})
    
    # Feature-based badges
    if len(ai_tools) >= 3:
        badges.append({"text": "AI接力赛", "level": "epic"})
    
    # Note-based badges
    note = (project.get("note") or "").lower()
    one_liner = (project.get("one_liner") or "").lower()
    combined = note + " " + one_liner
    
    if any(kw in combined for kw in ["文档", "knowledge", "笔记", "整理"]):
        if session_count >= 10:
            badges.append({"text": "知识积累", "level": ""})
    
    if any(kw in combined for kw in ["图片", "ppt", "报告", "可视化", "生图"]):
        badges.append({"text": "视觉产出", "level": ""})
    
    return badges


def compute_fun_stats(timestamps: List[datetime]) -> Dict[str, Any]:
    stats: Dict[str, Any] = {
        "session_count": len(timestamps),
        "night_sessions": 0,
        "early_sessions": 0,
        "weekend_sessions": 0,
        "busiest_month": None,
        "longest_streak_days": 0,
        "earliest": None,
        "latest": None,
        "monthly_rhythm": {},
        "busiest_day": None,
        "busiest_day_count": 0,
        "favorite_hour": None,
        "favorite_hour_count": 0,
        "active_months": 0,
    }
    if not timestamps:
        return stats

    month_counts: Dict[str, int] = {}
    day_counts: Dict[date, int] = {}
    hour_counts: Dict[int, int] = {}
    days: set = set()
    for ts in timestamps:
        if ts.hour >= 23 or ts.hour < 5:
            stats["night_sessions"] += 1
        if 5 <= ts.hour < 7:
            stats["early_sessions"] += 1
        if ts.weekday() >= 5:
            stats["weekend_sessions"] += 1
        month_key = ts.strftime("%Y-%m")
        month_counts[month_key] = month_counts.get(month_key, 0) + 1
        day_counts[ts.date()] = day_counts.get(ts.date(), 0) + 1
        hour_counts[ts.hour] = hour_counts.get(ts.hour, 0) + 1
        days.add(ts.date())

    stats["busiest_month"] = max(month_counts.items(), key=lambda kv: kv[1])[0]
    stats["earliest"] = min(timestamps).isoformat()
    stats["latest"] = max(timestamps).isoformat()

    # monthly_rhythm: 每月会话分布
    stats["monthly_rhythm"] = dict(sorted(month_counts.items()))
    stats["active_months"] = len(month_counts)

    top_day, top_day_count = max(day_counts.items(), key=lambda kv: kv[1])
    stats["busiest_day"] = top_day.isoformat()
    stats["busiest_day_count"] = top_day_count

    top_hour, top_hour_count = max(hour_counts.items(), key=lambda kv: kv[1])
    stats["favorite_hour"] = top_hour
    stats["favorite_hour_count"] = top_hour_count

    # 时刻记录：跨夜换算后比较（0-5 点视为当晚的延续）
    def _clock_key(ts: datetime) -> tuple:
        h = ts.hour + 24 if ts.hour < 6 else ts.hour
        return (h, ts.minute)

    latest_ts = max(timestamps, key=_clock_key)
    earliest_ts = min(timestamps, key=lambda ts: (ts.hour, ts.minute))
    stats["latest_clock"] = latest_ts.strftime("%H:%M")
    stats["earliest_clock"] = earliest_ts.strftime("%H:%M")

    # 最长神隐：相邻活跃日之间的最大间隔
    ordered_days = sorted(days)
    longest_gap = 0
    for prev_day, next_day in zip(ordered_days, ordered_days[1:]):
        longest_gap = max(longest_gap, (next_day - prev_day).days - 1)
    stats["longest_gap_days"] = longest_gap

    streak = best = 0
    prev: Optional[date] = None
    for day in sorted(days):
        streak = streak + 1 if prev is not None and (day - prev).days == 1 else 1
        best = max(best, streak)
        prev = day
    stats["longest_streak_days"] = best
    return stats


# AI 腔禁用词（写作指南第三章的确定性兜底）
# 命中不阻断构建，但会在输出里带 style_warnings，终端也会警告——
# 文案风格的最后一道不靠模型自觉的关卡。
AI_TONE_PHRASES = [
    "协助", "赋能", "闭环", "抓手", "打磨", "落地", "深度协作", "多轮迭代",
    "成功完成", "圆满", "卓越", "收获满满", "期待下", "充分", "显著提升",
    "有效提升", "全面推进", "稳步推进", "高质量", "取得了", "实现了",
]


_NOUN_SPEECH = {"本月": "这个月", "本季": "这个季度", "今年": "今年", "这段时间": "这段时间"}


def build_share_text(stats: Dict[str, Any], fun: Dict[str, Any], noun: str, label: str) -> str:
    """确定性兜底的分享文案（100-150 字）。优先由 Agent 在 narrative.share_text 代写，
    缺失时才用这里按数据特征选骨架：深夜型 / 冲刺型 / 日常型。"""
    sessions = stats.get("sessions_total") or 0
    agents = stats.get("agents_count") or 0
    projects = stats.get("projects_count") or 0
    top = stats.get("top_agent") or "AI"
    ts_count = fun.get("session_count") or 0
    night = fun.get("night_sessions") or 0
    weekend = fun.get("weekend_sessions") or 0
    streak = fun.get("longest_streak_days") or 0
    busiest_day_count = fun.get("busiest_day_count") or 0
    latest_clock = str(fun.get("latest_clock") or "")
    spoken_noun = _NOUN_SPEECH.get(noun, "这段时间")

    night_heavy = ts_count > 0 and night / ts_count > 0.2
    sprint = streak >= 14 or (ts_count > 0 and busiest_day_count >= max(10, ts_count * 0.12))

    if night_heavy:
        detail = f"{night} 次是半夜聊的"
        if latest_clock:
            clock = latest_clock[1:] if latest_clock.startswith("0") else latest_clock
            hour = int(latest_clock.split(":")[0])
            prefix = "凌晨 " if hour < 6 else ("晚上 " if hour >= 18 else "")
            detail += f"，最晚一回耗到{prefix}{clock}"
        if streak >= 3:
            detail += f"，最长连续 {streak} 天没断过"
        return (
            f"刚翻了自己{label}的 AI 使用记录，有点不好意思：{sessions} 次会话，"
            f"{agents} 个 AI 干员轮着叫，推进了 {projects} 个项目。{detail}。"
            f"说是工具，其实更像搭子——{top} 被我使唤得最狠。"
            f"{spoken_noun}我没怎么卷，是 AI 在替我卷。"
        )
    if sprint:
        detail = ""
        if busiest_day_count:
            detail += f"，最猛的一天聊了 {busiest_day_count} 次"
        if streak >= 3:
            detail += f"，最长连续 {streak} 天没歇过"
        return (
            f"{label}算是跟 AI 干了票大的：{sessions} 次会话、{projects} 个项目同时推{detail}。"
            f"{agents} 个干员里 {top} 出力最多。活儿是 AI 干的，主意是我拿的——这买卖不亏。"
        )
    detail = f"，{weekend} 次是周末聊的" if weekend else ""
    return (
        f"翻了下{label}的 AI 使用记录：{sessions} 次会话，{agents} 个干员，"
        f"{projects} 个项目，不卷不躺，稳定输出{detail}。用得最顺手的是 {top}。"
        f"说不上轰轰烈烈，但一个人懒得干的琐碎活儿，确实都交出去了。"
    )


def check_writing_style(data: Dict[str, Any]) -> List[str]:
    """Scan narrative + agent notes for AI-tone phrases. Returns warnings."""
    texts: List[tuple[str, str]] = []
    narrative = data.get("narrative") or {}
    if narrative.get("headline"):
        texts.append(("narrative.headline", str(narrative["headline"])))
    for i, p in enumerate(narrative.get("paragraphs") or []):
        texts.append((f"narrative.paragraphs[{i}]", str(p)))
    if narrative.get("share_text"):
        texts.append(("narrative.share_text", str(narrative["share_text"])))
    for agent in data.get("agents") or []:
        note = (agent or {}).get("note")
        if note:
            texts.append((f"agents[{agent.get('name', '?')}].note", str(note)))

    warnings: List[str] = []
    for location, text in texts:
        hits = [phrase for phrase in AI_TONE_PHRASES if phrase in text]
        if hits:
            warnings.append(f"{location} 含 AI 腔用词: {'、'.join(hits)}")
    return warnings


def build(data: Dict[str, Any]) -> Dict[str, Any]:
    missing = [k for k in ("owner", "period_start", "period_end") if not data.get(k)]
    if missing:
        raise ValueError(f"缺少必填字段: {', '.join(missing)}")

    start = parse_date(data["period_start"], "period_start")
    end = parse_date(data["period_end"], "period_end")
    if end < start:
        raise ValueError("period_end 不能早于 period_start")

    agents = data.get("agents") or []
    if not isinstance(agents, list):
        raise ValueError("agents 必须是数组")
    normalized_agents = []
    for row in agents:
        name = (row or {}).get("name")
        if not name:
            raise ValueError("agents 中每一项都必须有 name")
        session_count = row.get("session_count")
        if session_count is not None and (not isinstance(session_count, int) or session_count < 0):
            raise ValueError(f"agent {name} 的 session_count 必须是非负整数")
        agent_data = {
            "name": str(name),
            "emoji": row.get("emoji"),
            "session_count": session_count,
            "first_seen": row.get("first_seen"),
            "last_seen": row.get("last_seen"),
            "note": row.get("note"),
            "tags": generate_agent_tags(row, period_timestamps(row, start, end)),
        }
        normalized_agents.append(agent_data)

    projects = data.get("projects") or []
    if not isinstance(projects, list):
        raise ValueError("projects 必须是数组")
    normalized_projects = []
    for row in projects:
        name = (row or {}).get("name")
        if not name:
            raise ValueError("projects 中每一项都必须有 name")
        milestones = row.get("milestones") or []
        for m in milestones:
            parse_date(m["date"], f"project {name} 的 milestone.date")
        
        # 自动推算 milestones：如果项目没有提供 milestones，从全局 session_timestamps 推算基础里程碑
        if not milestones:
            session_count_val = row.get("session_count") or 0
            active_days_val = row.get("active_days") or 0
            if session_count_val > 0 and active_days_val > 0:
                # 暂存为占位符，后面会在 timestamps 解析后从全局时间戳推算
                # 这里标记需要自动生成，等 timestamps 可用后再填充
                milestones = [{"_auto": True}]  # placeholder
        
        session_count = row.get("session_count")
        if session_count is not None and (not isinstance(session_count, int) or session_count < 0):
            raise ValueError(f"project {name} 的 session_count 必须是非负整数")
        active_days = row.get("active_days")
        if active_days is not None and (not isinstance(active_days, int) or active_days <= 0):
            raise ValueError(f"project {name} 的 active_days 必须是正整数")
        
        # Merge existing badges with auto-generated badges
        existing_badges = [
            {"text": str(b.get("text", "")) if isinstance(b, dict) else str(b),
             "level": (b.get("level") if isinstance(b, dict) else None)}
            for b in (row.get("badges") or [])
        ]
        auto_badges = generate_project_badges(row)
        
        normalized_projects.append({
            "name": str(name),
            "one_liner": row.get("one_liner"),
            "ai_tools": list(row.get("ai_tools") or []),
            "activity": row.get("activity"),
            "session_count": session_count,
            "active_days": active_days,
            "milestones": [
                {"date": m["date"], "text": str(m.get("text", ""))} for m in milestones
            ],
            "badges": existing_badges + auto_badges,
        })

    narrative = data.get("narrative") or {}
    paragraphs = narrative.get("paragraphs") or []

    timestamps = period_timestamps(data, start, end)

    # 自动推算项目 milestones：如果项目没有提供 milestones，从全局 timestamps 推算基础里程碑
    for proj in normalized_projects:
        if proj["milestones"] and proj["milestones"][0].get("_auto"):
            # 需要自动生成
            proj["milestones"] = []
            if timestamps:
                sorted_ts = sorted(timestamps)
                # 项目启动：周期内第一个会话
                first_date = sorted_ts[0].strftime("%Y-%m-%d")
                proj["milestones"].append({"date": first_date, "text": f"{proj['name']} 项目启动"})
                
                # 如果 active_days >= 7，添加中期里程碑（高峰期）
                if proj.get("active_days", 0) >= 7 and len(sorted_ts) >= 3:
                    mid_idx = len(sorted_ts) // 2
                    mid_date = sorted_ts[mid_idx].strftime("%Y-%m-%d")
                    proj["milestones"].append({"date": mid_date, "text": f"{proj['name']} 持续迭代"})
                
                # 最后更新：周期内最后一个会话
                last_date = sorted_ts[-1].strftime("%Y-%m-%d")
                proj["milestones"].append({"date": last_date, "text": f"{proj['name']} 最近更新"})

    sessions_total = sum(a["session_count"] or 0 for a in normalized_agents)
    top_agent = None
    if any(a["session_count"] for a in normalized_agents):
        top_agent = max(
            (a for a in normalized_agents if a["session_count"]),
            key=lambda a: a["session_count"],
        )["name"]

    timeline = []
    for proj in normalized_projects:
        for m in proj["milestones"]:
            timeline.append({"date": m["date"], "project": proj["name"], "text": m["text"]})
    timeline.sort(key=lambda t: t["date"])

    # 时间线兜底：没有里程碑时，从真实会话时间戳按月计数，避免时间线整块消失
    if not timeline and timestamps:
        monthly: Dict[str, int] = {}
        for ts in timestamps:
            key = ts.strftime("%Y-%m")
            monthly[key] = monthly.get(key, 0) + 1
        for month in sorted(monthly):
            timeline.append({
                "date": f"{month}-01",
                "project": "",
                "text": f"这个月并肩作战 {monthly[month]} 次",
            })

    fun = compute_fun_stats(timestamps)
    # 复盘周期覆盖的自然月数（供「月度全勤」判定）
    fun["period_months"] = (end.year - start.year) * 12 + end.month - start.month + 1

    # 计算新增统计字段
    # project_density: 单项目密度（会话数/活跃天数）
    project_density = None
    if normalized_projects:
        densities = []
        for p in normalized_projects:
            if p.get("session_count") and p.get("active_days"):
                densities.append({
                    "project": p["name"],
                    "density": round(p["session_count"] / p["active_days"], 1),
                    "sessions": p["session_count"],
                    "days": p["active_days"],
                })
        if densities:
            project_density = max(densities, key=lambda d: d["density"])

    # agent_combo: 多Agent接力（项目使用了多个Agent）
    agent_combo = []
    for p in normalized_projects:
        if len(p.get("ai_tools") or []) >= 2:
            agent_combo.append({
                "project": p["name"],
                "agents": p["ai_tools"],
                "count": len(p["ai_tools"]),
            })
    agent_combo.sort(key=lambda x: x["count"], reverse=True)

    # top_dedication: Agent在单项目的占比
    top_dedication = None
    if normalized_agents and normalized_projects:
        dedications = []
        for agent in normalized_agents:
            if not agent.get("session_count"):
                continue
            for proj in normalized_projects:
                if agent["name"] in (proj.get("ai_tools") or []) and proj.get("session_count"):
                    ratio = round(proj["session_count"] / agent["session_count"] * 100, 1)
                    dedications.append({
                        "agent": agent["name"],
                        "project": proj["name"],
                        "ratio": ratio,
                        "project_sessions": proj["session_count"],
                        "agent_sessions": agent["session_count"],
                    })
        if dedications:
            top_dedication = max(dedications, key=lambda d: d["ratio"])

    result = {
        "schema_version": SCHEMA_VERSION,
        "meta": {
            "skill": SKILL_NAME,
            "skill_version": skill_version(),
            "owner": str(data["owner"]),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "period_label": period_label(start, end),
            "period_noun": period_noun(start, end),
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            
        },
        "stats": {
            "agents_count": len(normalized_agents),
            "projects_count": len(normalized_projects),
            "sessions_total": sessions_total,
            "top_agent": top_agent,
            "project_density": project_density,
            "agent_combo": agent_combo,
            "top_dedication": top_dedication,
        },
        "fun_stats": fun,
        "agents": normalized_agents,
        "projects": normalized_projects,
        "timeline": timeline,
        "narrative": {
            "headline": narrative.get("headline"),
            "paragraphs": [str(p) for p in paragraphs],
        },
    }

    style_warnings = check_writing_style(data)

    # 分享文案：Agent 代写（narrative.share_text）优先，缺失时用确定性骨架兜底
    provided_share = str(narrative.get("share_text") or "").strip()
    if provided_share and len(provided_share) > 160:
        style_warnings.append(
            f"narrative.share_text 太长了（{len(provided_share)} 字），分享到微信/朋友圈建议 100-150 字"
        )
    result["share_text"] = provided_share or build_share_text(
        result["stats"], fun, period_noun(start, end), period_label(start, end)
    )

    if style_warnings:
        result["style_warnings"] = style_warnings
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Aggregate curated discovery data into report_data.json.")
    parser.add_argument("input", type=Path, help="report_input.json assembled by the Agent.")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output report_data.json path.")
    args = parser.parse_args()

    data = json.loads(args.input.read_text(encoding="utf-8"))
    result = build(data)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: wrote {args.output} (agents={result['stats']['agents_count']}, projects={result['stats']['projects_count']})")
    for warning in result.get("style_warnings") or []:
        print(f"⚠ 风格警告：{warning}", file=sys.stderr)
    if result.get("style_warnings"):
        print(
            "⚠ narrative/评语命中 AI 腔用词，请按 narrative-writing-guide.md 重写后再跑一遍本脚本。",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
