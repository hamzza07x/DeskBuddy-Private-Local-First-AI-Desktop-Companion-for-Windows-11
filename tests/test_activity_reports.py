"""Activity classification, session grouping, daily analysis and report generation tests."""

from __future__ import annotations

import html as html_lib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.activity.activity_aggregator import ActivityAggregator
from app.activity.activity_classifier import (
    CANONICAL_CATEGORIES,
    CLASSIFICATIONS,
    ActivityClassifier,
    canonical_category,
    related_categories,
)
from app.activity.session_manager import (
    CREDIT_CAP_SECONDS,
    INITIAL_CREDIT_SECONDS,
    Observation,
    SessionManager,
    _assign_credit,
    is_related,
)
from app.database.models import AnalysisResult
from app.reports.daily_analyzer import DailyAnalyzer
from app.reports.report_generator import ReportGenerationError, ReportGenerator
from tests.conftest import insert_analyzed, insert_duplicate, make_analysis

DAY = "2026-12-25"


# --------------------------------------------------------------------------- classifier
def test_canonical_categories_are_stable_and_aliases_map_cleanly():
    assert len(CANONICAL_CATEGORIES) == 16
    assert set(CLASSIFICATIONS) == {"productive", "neutral", "distracting", "uncertain"}
    assert canonical_category("Programming") == "Programming"
    assert canonical_category("coding") == "Programming"
    assert canonical_category("Debugging Python code") == "Programming"
    assert canonical_category("studying for exams") == "University Work"
    assert canonical_category("  social_media ") == "Social Media"
    assert canonical_category("researching libraries") == "Research"
    assert canonical_category("") == "Idle or Uncertain"
    assert canonical_category("quantum basket weaving") == "Idle or Uncertain"


def test_related_categories_clusters():
    assert related_categories("Programming", "Programming")
    assert related_categories("Programming", "Research")
    assert related_categories("Writing", "University Work")
    assert related_categories("Design", "Content Creation")
    assert not related_categories("Programming", "Entertainment")
    assert not related_categories("Programming", "Social Media")


def test_enrichment_applies_low_confidence_and_idle_policies():
    classifier = ActivityClassifier(low_confidence_threshold=0.55)
    confident = classifier.enrich(
        AnalysisResult(
            application="Visual Studio Code", activity_category="coding",
            task_description="Editing  main.py", activity_classification="Productive",
            confidence=0.9, visible_evidence=[" code editor ", ""],
        ),
        active_app="Code",
    )
    assert confident.activity_category == "Programming"
    assert confident.activity_classification == "productive"
    assert confident.task_description == "Editing main.py"
    assert confident.visible_evidence == ["code editor"]

    low = classifier.enrich(
        AnalysisResult(
            application="", activity_category="Programming", task_description="Editing code",
            activity_classification="productive", confidence=0.3,
        ),
        active_app="Code.exe", captured_at="2026-12-25T10:00:00",
    )
    assert low.activity_category == "Programming"
    assert low.activity_classification == "uncertain"
    assert low.task_description == "Uncertain: Editing code"
    assert low.application == "Code.exe"
    assert low.timestamp == "2026-12-25T10:00:00"

    idle = classifier.enrich(
        AnalysisResult(
            application="Desktop", activity_category="idle", task_description="",
            activity_classification="neutral", confidence=0.9,
        )
    )
    assert idle.activity_category == "Idle or Uncertain"
    assert idle.activity_classification == "uncertain"
    assert idle.task_description == "No task description was supported by the visible evidence."

    bogus = classifier.enrich(
        AnalysisResult(
            application="X", activity_category="Reading", task_description="Docs",
            activity_classification="amazing", confidence=0.8,
        )
    )
    assert bogus.activity_classification == "uncertain"  # unknown labels are never trusted

    already_prefixed = classifier.enrich(
        AnalysisResult(
            application="X", activity_category="Reading", task_description="Uncertain: maybe docs",
            activity_classification="uncertain", confidence=0.2,
        )
    )
    assert already_prefixed.task_description == "Uncertain: maybe docs"

    # A timestamp hallucinated by the model never overrides the real capture time.
    hallucinated = classifier.enrich(
        AnalysisResult(
            application="Visual Studio Code", activity_category="Programming", task_description="Editing code",
            activity_classification="productive", confidence=0.9, timestamp="2024-04-05T10:00:00",
        ),
        active_app="Code", captured_at="2026-12-26T09:00:00",
    )
    assert hallucinated.timestamp == "2026-12-26T09:00:00"


# --------------------------------------------------------------------------- credit & sessions
def _obs(sid: int, when: datetime, *, app="Visual Studio Code", category="Programming", text="Editing main.py", classification="productive", confidence=0.9, status="analyzed"):
    return Observation(
        screenshot_id=sid, captured_at=when.isoformat(), timestamp=when,
        active_app=app, process_name="", window_title="", capture_status=status,
        duplicate_of=None, website="", application=app, category=category,
        task_description=text, classification=classification, confidence=confidence,
    )


def test_credit_assignment_caps_gaps_and_credits_final_observation():
    base = datetime(2026, 12, 25, 9, 0, 0)
    observations = [
        _obs(1, base),
        _obs(2, base + timedelta(minutes=2)),
        _obs(3, base + timedelta(minutes=12)),  # 10 minute gap -> capped at 300s
        _obs(4, base + timedelta(minutes=13)),
    ]
    _assign_credit(observations)
    assert [o.credit_seconds for o in observations] == [120.0, 300.0, 60.0, float(INITIAL_CREDIT_SECONDS)]
    assert CREDIT_CAP_SECONDS == 300


def test_is_related_requires_shared_topic_for_cross_cluster_switches():
    # Same app is always related.
    assert is_related("Programming", "Code", "x", "Reading", "Code", "y")
    # Same category counts as related unless evidence says otherwise.
    assert is_related("Programming", "Code", "editing", "Programming", "Terminal", "running tests")
    # Related clusters need shared keywords.
    assert is_related("Programming", "Code", "Python asyncio event loop", "Research", "Chrome", "Python asyncio documentation")
    assert not is_related("Programming", "Code", "editing main.py", "Research", "Chrome", "holiday flights")
    # Unrelated clusters / apps are never merged.
    assert not is_related("Programming", "Code", "editing main.py", "Entertainment", "YouTube", "watching a video")


def _populate_day(db):
    """Five analyzed captures + one duplicate across three sessions on 2026-12-25."""
    day = datetime(2026, 12, 25, 9, 0, 0)
    code_text = "Editing main.py to add a parser"
    ids = {}
    ids["code1"] = insert_analyzed(db, day, analysis=make_analysis(
        category="Programming", description=code_text, confidence=0.9))
    ids["code2"] = insert_analyzed(db, day + timedelta(minutes=1), analysis=make_analysis(
        category="Programming", description=code_text, confidence=0.88))
    ids["dup"] = insert_duplicate(db, day + timedelta(minutes=2), ids["code2"])
    ids["code3"] = insert_analyzed(db, day + timedelta(minutes=10), analysis=make_analysis(
        category="Programming", description=code_text, confidence=0.86))
    ids["chrome"] = insert_analyzed(
        db, day + timedelta(hours=1, minutes=0),
        active_app="Google Chrome", process_name="chrome.exe", window_title="Python docs - Google Chrome",
        analysis=make_analysis(
            application="Google Chrome", website="docs.python.org", category="Reading",
            description="Reading Python documentation", confidence=0.8),
    )
    ids["youtube"] = insert_analyzed(
        db, day + timedelta(hours=1, minutes=5),
        active_app="YouTube", process_name="chrome.exe", window_title="Video - YouTube",
        analysis=make_analysis(
            application="YouTube", category="Entertainment",
            description="Watching a video", classification="distracting", confidence=0.75),
    )
    return ids


def test_session_grouping_merges_related_segments_and_splits_unrelated_activity(db):
    ids = _populate_day(db)
    sessions = SessionManager(db).rebuild_day(DAY)
    assert len(sessions) == 3

    coding, reading, video = sessions
    # Session 1: 4 observations (one duplicate), two segments separated by an 8-minute gap.
    assert coding["primary_application"] == "Visual Studio Code"
    assert coding["activity_category"] == "Programming"
    assert coding["classification"] == "productive"
    assert coding["screenshot_count"] == 4
    assert coding["unique_observations"] == 3
    assert coding["duplicate_observations"] == 1
    assert len(coding["segments"]) == 2
    assert coding["start_time"] == "2026-12-25T09:00:00"
    # The last coding observation is credited until the next observation (10:00),
    # capped at 300 s, so its credit ends at 09:15.
    assert coding["end_time"] == "2026-12-25T09:15:00"
    assert coding["observed_seconds"] == pytest.approx(720.0)  # 60 + 60 + 300 + 300
    assert coding["duration_is_estimate"] is True
    assert coding["screenshot_ids"] == [ids["code1"], ids["code2"], ids["dup"], ids["code3"]]
    assert "Editing main.py to add a parser" in coding["evidence"]
    # Credit-weighted mean confidence: (60*0.9 + 60*0.88 + 300*0.88 + 300*0.86) / 720.
    assert coding["confidence"] == pytest.approx(0.8733, abs=0.002)

    # Session 2: browser reading, credited until the next observation 5 minutes later.
    assert reading["primary_application"] == "Google Chrome"
    assert reading["activity_category"] == "Reading"
    assert reading["observed_seconds"] == pytest.approx(300.0)
    assert reading["classification"] == "productive"

    # Session 3: unrelated app/category becomes its own session.
    assert video["primary_application"] == "YouTube"
    assert video["activity_category"] == "Entertainment"
    assert video["classification"] == "distracting"
    assert video["observed_seconds"] == pytest.approx(60.0)
    assert len(video["segments"]) == 1

    stored = db.list_sessions(DAY)
    assert len(stored) == 3
    assert stored[0]["segments"][0]["screenshot_count"] == 3


def test_sessions_split_when_gap_exceeds_merge_window(db):
    day = datetime(2026, 12, 25, 9, 0, 0)
    insert_analyzed(db, day, analysis=make_analysis(description="Editing main.py"))
    insert_analyzed(db, day + timedelta(minutes=25), analysis=make_analysis(description="Editing main.py"))
    sessions = SessionManager(db).rebuild_day(DAY)
    assert len(sessions) == 2
    assert sessions[0]["observed_seconds"] == pytest.approx(300.0)  # capped credit
    assert sessions[1]["observed_seconds"] == pytest.approx(60.0)  # final observation credit


def test_sessions_merge_two_segments_within_fifteen_minute_window(db):
    day = datetime(2026, 12, 25, 9, 0, 0)
    insert_analyzed(db, day, analysis=make_analysis(description="Editing main.py"))
    insert_analyzed(db, day + timedelta(minutes=20), analysis=make_analysis(description="Editing main.py"))
    sessions = SessionManager(db).rebuild_day(DAY)
    # 09:00 crediting ends at 09:05; 09:20 is exactly 900 s later and related -> merged.
    assert len(sessions) == 1
    assert len(sessions[0]["segments"]) == 2
    assert sessions[0]["start_time"] == "2026-12-25T09:00:00"
    assert sessions[0]["end_time"] == "2026-12-25T09:21:00"
    assert sessions[0]["observed_seconds"] == pytest.approx(360.0)


def test_sessions_ignore_low_confidence_productive_claims(db):
    day = datetime(2026, 12, 25, 9, 0, 0)
    insert_analyzed(db, day, analysis=make_analysis(description="Some code", confidence=0.35))
    sessions = SessionManager(db).rebuild_day(DAY)
    assert sessions[0]["classification"] == "uncertain"


# --------------------------------------------------------------------------- aggregator
def test_aggregator_estimates_observed_coverage_and_distributions(enabled_app):
    db = enabled_app.db
    _populate_day(db)
    snapshot = ActivityAggregator(db).collect(DAY)
    assert snapshot["capture_count"] == 6
    assert snapshot["analyzed_count"] == 5
    assert snapshot["duplicate_count"] == 1
    assert snapshot["observation_count"] == 6
    assert snapshot["unique_analysis_count"] == 5
    # Sum of credits: 60 + 60 + 300 + 300 (coding) + 300 (reading) + 60 (video) = 1080s.
    assert snapshot["observed_seconds"] == pytest.approx(1080.0)
    assert snapshot["observed_minutes"] == pytest.approx(18.0)
    # Window runs 09:00:00 -> 10:06:00 = 3960s; unknown = 3960 - 1080 = 2880s (48 min).
    assert snapshot["coverage_seconds"] == pytest.approx(3960.0)
    assert snapshot["unknown_seconds"] == pytest.approx(2880.0)
    assert snapshot["coverage_start"] == "2026-12-25T09:00:00"
    assert snapshot["coverage_end"] == "2026-12-25T10:06:00"
    assert snapshot["category_distribution"] == {"Programming": 12.0, "Reading": 5.0, "Entertainment": 1.0}
    assert snapshot["app_distribution"]["Visual Studio Code"] == pytest.approx(12.0)
    assert snapshot["classification_distribution"]["productive"] == pytest.approx(17.0)
    assert snapshot["classification_distribution"]["distracting"] == pytest.approx(1.0)
    assert snapshot["model_used"] == "qwen3-vl:2b-instruct"
    assert snapshot["mean_confidence"] == pytest.approx((0.9 + 0.88 + 0.86 + 0.8 + 0.75) / 5, abs=0.001)
    assert set(snapshot["hourly_seconds"]) == {"9", "10"}
    # Observed + unknown always reconstructs the coverage window.
    assert snapshot["observed_seconds"] + snapshot["unknown_seconds"] == pytest.approx(snapshot["coverage_seconds"])
    described = ActivityAggregator.describe_snapshot(snapshot)
    assert described["observed"] == "18m"
    assert described["coverage"] == "1h 06m"
    assert described["unknown"] == "48m"


# --------------------------------------------------------------------------- daily analyzer
def test_daily_analyzer_produces_evidence_based_sections(enabled_app):
    db = enabled_app.db
    _populate_day(db)
    analyzer = DailyAnalyzer(db, enabled_app.current_settings)
    snapshot, analysis, recommendations = analyzer.analyze_day(DAY)

    assert analysis["report_date"] == DAY
    assert analysis["generated_by"] == "deterministic evidence-based analyzer"
    assert [s["id"] for s in analysis["sections"]] == list("ABCDEFGH")
    sec_a, sec_b, sec_c, sec_d, sec_e, sec_f, sec_g, sec_h = analysis["sections"]
    assert "facts" in sec_a and "examples" in sec_d and "limitation_bullets" in sec_h
    for section in analysis["sections"]:
        assert section["title"] and isinstance(section["paragraphs"], list) and isinstance(section["bullets"], list)

    # Evidence in section A: timestamps, counts, categories and explicit estimate wording.
    a_text = " ".join(sec_a["paragraphs"] + sec_a["bullets"])
    assert "6 screenshots" in a_text and "5 analyzed locally" in a_text and "near-identical duplicates" in a_text
    assert "2026-12-25" in a_text
    assert "Programming" in a_text
    assert "estimates" in a_text.lower()
    facts = {f["label"]: f["value"] for f in sec_a["facts"]}
    assert facts["Screenshots recorded"] == "6"
    assert facts["Analyzed locally"] == "5"
    assert facts["Activity sessions"] == "3"
    # Section B lists the three grouped sessions with estimated durations.
    b_text = "\n".join(sec_b["bullets"])
    assert len(sec_b["bullets"]) == 3
    assert "09:00–09:15" in b_text
    assert "Visual Studio Code" in b_text and "Google Chrome" in b_text and "YouTube" in b_text
    # Section C: category shares against observed time only.
    c_text = " ".join(sec_c["bullets"])
    assert "Programming: ~12.0 min est." in c_text
    assert "Reading: ~5.0 min est." in c_text
    assert "Entertainment: ~1.0 min est." in c_text
    assert sec_c["app_bullets"]
    # Section D: labels without a manufactured score.
    d_text = " ".join(sec_d["paragraphs"] + sec_d["bullets"])
    assert "does not compute a productivity score" in d_text
    assert "Productive: ~17.0 min est." in d_text
    assert "Distracting: ~1.0 min est." in d_text
    assert any("Distracting example" in ex for ex in sec_d["examples"])
    # Section H carries limitations and rule-based recommendations.
    assert "limitation_bullets" in sec_h and len(sec_h["limitation_bullets"]) >= 4
    cats = {r["category"] for r in recommendations}
    assert "coverage" in cats  # 79% of the window was uncovered
    assert "awareness" in cats
    assert all({"category", "text", "rationale", "evidence", "confidence"} <= set(r) for r in recommendations)
    assert all(0.0 <= r["confidence"] <= 1.0 for r in recommendations)
    assert 1 <= len(recommendations) <= 8

    # Coverage block and quality block are explicit about estimation.
    assert analysis["coverage"]["method"].startswith("estimates")
    assert analysis["quality"]["coverage_is_estimate"] is True
    assert "capped at 5 minutes" in analysis["quality"]["duration_method"]

    # Persisted summary + recommendations are stored.
    summary = db.get_daily_summary(DAY)
    assert summary["capture_count"] == 6
    assert summary["analysis"]["report_date"] == DAY
    stored_recs = db.list_recommendations(DAY)
    assert len(stored_recs) == len(recommendations)


def test_daily_analyzer_is_deterministic_for_same_snapshot(enabled_app):
    db = enabled_app.db
    _populate_day(db)
    analyzer = DailyAnalyzer(db, enabled_app.current_settings)
    snapshot = ActivityAggregator(db).collect(DAY)
    first, recs_first = analyzer.build_analysis(snapshot)
    second, recs_second = analyzer.build_analysis(snapshot)
    assert first == second
    assert recs_first == recs_second


def test_daily_analyzer_empty_day_never_invents_activity(enabled_app):
    db = enabled_app.db
    analyzer = DailyAnalyzer(db, enabled_app.current_settings)
    snapshot, analysis, recommendations = analyzer.analyze_day("2026-12-23")
    assert snapshot["capture_count"] == 0
    assert snapshot["observed_seconds"] == 0.0
    assert "No analyzed activity was recorded for 2026-12-23" in analysis["executive_summary"]
    assert "does not infer activity" in analysis["executive_summary"]
    a_bullets = " ".join(analysis["sections"][0]["bullets"])
    assert "No screenshots were captured for this date" in a_bullets
    assert recommendations and recommendations[0]["category"] == "monitoring"
    d_text = " ".join(analysis["sections"][3]["paragraphs"] + analysis["sections"][3]["bullets"])
    assert "~0.0 min est." in d_text


def test_daily_analyzer_low_confidence_ratio_triggers_quality_recommendation(enabled_app):
    db = enabled_app.db
    day = datetime(2026, 12, 24, 9, 0, 0)
    insert_analyzed(db, day, analysis=make_analysis(description="Coding something", confidence=0.3))
    insert_analyzed(db, day + timedelta(minutes=1), analysis=make_analysis(description="Coding something", confidence=0.4))
    insert_analyzed(db, day + timedelta(minutes=2), analysis=make_analysis(description="Coding something", confidence=0.9))
    analyzer = DailyAnalyzer(db, enabled_app.current_settings)
    snapshot, analysis, recommendations = analyzer.analyze_day("2026-12-24")
    assert snapshot["low_confidence_count"] == 2
    assert snapshot["classification_distribution"].get("uncertain", 0) == pytest.approx(2.0)
    assert any(r["category"] == "data_quality" and "low-confidence" in r["text"] for r in recommendations)
    d_text = " ".join(analysis["sections"][3]["bullets"])
    assert "Uncertain: ~2.0 min est." in d_text


def test_refresh_if_changed_only_recomputes_when_counts_change(enabled_app):
    db = enabled_app.db
    analyzer = DailyAnalyzer(db, enabled_app.current_settings)
    assert analyzer.refresh_if_changed(DAY) is True  # no summary yet
    assert analyzer.refresh_if_changed(DAY) is False  # unchanged counts
    insert_analyzed(db, datetime(2026, 12, 25, 9, 0, 0))
    assert analyzer.refresh_if_changed(DAY) is True
    assert db.get_daily_summary(DAY)["capture_count"] == 1
    # Sensitive/withheld captures are counted but never become observations.
    sid = insert_analyzed(db, datetime(2026, 12, 25, 9, 1, 0))
    db.update_screenshot(sid, status="sensitive")
    assert analyzer.refresh_if_changed(DAY) is True
    snapshot, analysis, _ = analyzer.analyze_day(DAY)
    assert snapshot["sensitive_count"] == 1
    assert snapshot["analyzed_count"] == 1
    assert any("sensitive capture" in item for item in analysis["limitations"])


# --------------------------------------------------------------------------- report generation
def test_report_generator_writes_self_contained_html_and_txt(enabled_app):
    db, paths = enabled_app.db, enabled_app.paths
    _populate_day(db)
    generator = ReportGenerator(db, paths, enabled_app.current_settings)
    report = generator.generate(DAY)

    assert report["report_date"] == DAY
    assert report["html_path"] == "reports/2026/12/2026-12-25.html"
    assert report["txt_path"] == "reports/2026/12/2026-12-25.txt"
    html_file = paths.reports_dir / "2026" / "12" / "2026-12-25.html"
    txt_file = paths.reports_dir / "2026" / "12" / "2026-12-25.txt"
    assert report["html_file"] == html_file and report["txt_file"] == txt_file
    assert html_file.exists() and txt_file.exists()
    assert generator.resolve_html(report) == html_file
    assert generator.resolve_txt(report) == txt_file
    assert not list(html_file.parent.glob("*.tmp"))

    html = html_file.read_text(encoding="utf-8")
    txt = txt_file.read_text(encoding="utf-8")

    # HTML: dark self-contained document with no external resources or scripts.
    assert html.startswith("<!DOCTYPE html>") or "<!doctype html>" in html[:200].lower()
    assert re.search(r"<title>DeskBuddy Daily Report\s+[\u2013\u2014-]\s+2026-12-25</title>", html)
    for forbidden in ("http://", "https://", "<script", "<link", "@import", "url(http"):
        assert forbidden not in html.lower(), forbidden
    assert "<svg" in html

    # All eight evidence sections with titles.
    for section in report["analysis"]["sections"]:
        assert html_lib.escape(section["title"]) in html
        assert section["title"].upper() in txt
    assert "Visual Studio Code" in html and "YouTube" in html
    assert "DESKBUDDY DAILY ACTIVITY REPORT" in txt
    assert "2026-12-25" in txt
    # Estimate wording survives into both formats.
    assert "estimat" in html.lower() and "estimat" in txt.lower()
    assert "not a productivity score" in html.lower() or "not an objective productivity score" in html.lower()
    assert "productivity score" in txt.lower()

    # TXT mirrors the sections in order and has no raw HTML.
    positions = [txt.index(f"{section['id']}. {section['title'].upper()}") for section in report["analysis"]["sections"]]
    assert positions == sorted(positions)
    assert "<div" not in txt and "<svg" not in txt

    # Nothing about screenshot files or images leaks into the report files.
    for content in (html, txt):
        assert "screenshot_090000" not in content
        assert ".jpg" not in content and ".png" not in content
        assert "data:image" not in content

    # Database bookkeeping.
    stored = db.get_report(DAY)
    assert stored["html_path"] == report["html_path"]
    assert stored["txt_path"] == report["txt_path"]
    assert stored["analyzed_count"] == 5
    assert stored["observed_minutes"] == pytest.approx(18.0)
    assert db.list_reports()[0]["report_date"] == DAY
    assert db.get_daily_summary(DAY) is not None


def test_report_generator_accepts_datetime_and_date_objects(enabled_app):
    db, paths = enabled_app.db, enabled_app.paths
    generator = ReportGenerator(db, paths, enabled_app.current_settings)
    report = generator.generate(datetime(2026, 12, 22, 23, 30, 0))
    assert report["report_date"] == "2026-12-22"
    assert report["html_file"].exists()
    report2 = generator.generate(date(2026, 12, 21))
    assert report2["report_date"] == "2026-12-21"
    assert report2["txt_file"].exists()


def test_report_for_empty_day_is_honest_and_regeneration_updates(enabled_app):
    db, paths = enabled_app.db, enabled_app.paths
    generator = ReportGenerator(db, paths, enabled_app.current_settings)
    empty = generator.generate("2026-12-20")
    html = empty["html_file"].read_text(encoding="utf-8")
    txt = empty["txt_file"].read_text(encoding="utf-8")
    assert "No analyzed activity was recorded for 2026-12-20" in html
    assert "No analyzed activity was recorded for 2026-12-20" in txt
    assert "None" not in txt.replace("None.", "")  # no leaked Python None values
    assert "nan" not in txt.lower()

    # Adding activity and regenerating replaces the files and updates the stored row.
    insert_analyzed(db, datetime(2026, 12, 20, 10, 0, 0), analysis=make_analysis(description="Writing the report"))
    regenerated = generator.generate("2026-12-20")
    assert regenerated["analysis"]["counts"]["total"] == 1
    new_html = regenerated["html_file"].read_text(encoding="utf-8")
    assert "Writing the report" in new_html
    assert db.get_report("2026-12-20")["analyzed_count"] == 1
    assert len(db.list_reports()) == 1


def test_report_generator_wraps_failures(enabled_app, monkeypatch):
    db, paths = enabled_app.db, enabled_app.paths
    generator = ReportGenerator(db, paths, enabled_app.current_settings)

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(generator, "_atomic_write", boom)
    with pytest.raises(ReportGenerationError, match="Could not generate the report"):
        generator.generate(DAY)


def test_report_generator_escapes_model_text_in_html(enabled_app):
    db, paths = enabled_app.db, enabled_app.paths
    evil = make_analysis(description='<script>alert("x")</script> & <b>bold</b>')
    insert_analyzed(db, datetime(2026, 12, 19, 9, 0, 0), analysis=evil)
    report = ReportGenerator(db, paths, enabled_app.current_settings).generate("2026-12-19")
    html = report["html_file"].read_text(encoding="utf-8")
    assert "<script>alert" not in html
    assert "&lt;script&gt;alert" in html
    assert "&lt;b&gt;bold&lt;/b&gt;" in html
    # TXT keeps the literal description (plain text, no markup injection risk).
    assert '<script>alert("x")</script>' in report["txt_file"].read_text(encoding="utf-8")
