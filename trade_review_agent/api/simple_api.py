from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import threading
import time
import traceback
import csv
import base64
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlencode, urlparse
from uuid import uuid4
from zoneinfo import ZoneInfo

import requests

from trade_review_agent.auth_system import (
    adjust_user_credits,
    AuthError,
    acknowledge_update_notice,
    admin_dashboard,
    get_admin_email_campaign_detail,
    list_admin_email_campaigns,
    list_admin_email_deliveries,
    list_admin_feedback,
    list_admin_orders,
    list_admin_update_notices,
    list_admin_users,
    bind_user_email,
    confirm_credit_order,
    cancel_membership_order,
    confirm_membership_order,
    consume_feature_credit,
    consume_feature_credit_once,
    create_credit_order,
    has_feature_access,
    create_membership_order,
    create_daily_top5_email_campaign,
    create_daily_top5_close_email_campaign,
    create_ai_report_email_campaign,
    create_update_notice,
    credit_packages,
    create_order,
    credit_checkout_config,
    ensure_feature_credit_available,
    get_order,
    get_order_by_order_no,
    get_current_user,
    get_feedback_attachment,
    latest_credit_order,
    latest_membership_order,
    latest_open_membership_order,
    membership_order_history,
    manual_grant_membership,
    list_pending_update_notices,
    grant_credits_to_all_users,
    init_auth_db,
    latest_published_update_notice,
    list_update_notices,
    login_admin_password_user,
    login_password_user,
    logout_user,
    mark_order_paid_by_order_no,
    mark_order_paid,
    membership_plans,
    process_bounce_imap_inbox,
    process_next_update_email,
    process_next_daily_top5_email,
    process_next_daily_top5_close_email,
    process_next_ai_report_email,
    public_credit_catalog,
    public_membership_catalog,
    publish_update_notice,
    register_password_user,
    reset_user_password,
    send_password_reset_code,
    get_top5_close_result,
    require_admin,
    require_user,
    reject_credit_order,
    reject_membership_order,
    review_feedback,
    retry_update_email_campaign,
    retry_daily_top5_email_campaign,
    retry_daily_top5_close_email_campaign,
    retry_ai_report_email_campaign,
    recover_update_email_queue,
    recover_daily_top5_email_queue,
    recover_daily_top5_close_email_queue,
    recover_ai_report_email_queue,
    send_email_code,
    send_email_binding_code,
    send_email_provider_test,
    set_user_status,
    submit_credit_payment,
    submit_membership_payment,
    submit_feedback,
    UpdateEmailSMTPSession,
    unpublish_update_notice,
    update_update_notice,
    set_update_email_preference,
)
from trade_review_agent.legal_agreements import registration_agreement_payload
from trade_review_agent.outlook_graph import (
    OutlookGraphError,
    begin_outlook_connection,
    complete_outlook_connection,
    disconnect_outlook,
    poll_outlook_device_connection,
    provider_status,
    set_active_provider,
)
from trade_review_agent.watch.alerts import AlertPlan, evaluate_plans, event_dedupe_key, load_plans, save_plans
from trade_review_agent.auction_strength.top1_performance import (
    auction_top1_next_refresh_at,
    auction_top1_performance_payload,
    refresh_top1_performance,
)
from trade_review_agent.ocr.ai_trade_parser import TradeParsingError
from trade_review_agent.common.config import load_env
from trade_review_agent.ocr.ocr_trades import trade_file_to_trade_csv
from trade_review_agent.common.openai_agent_api import OpenAIAgentError
from trade_review_agent.market.stock_resolver import resolve_stock_code
from trade_review_agent.review.final_wang_agent.agent import FinalWangAgentError
from trade_review_agent.review.market_day_agent.agent import MarketDayAgentError, normalize_market_date, run_market_day_agent
from trade_review_agent.review.simple_wang_report import run_simple_wang_review
from trade_review_agent.watch.voice_settings import VoiceSettings, load_voice_settings, normalize_voice_settings, save_voice_settings, voice_settings_payload
from trade_review_agent.watch.watch_agent import build_watch_plan, narrate_alert_event, preview_voice_line
from trade_review_agent.watch.watch_form_ocr import extract_watch_form_from_image
from trade_review_agent.stock_research import (
    admin_list_jobs as list_admin_stock_research_jobs,
    benchmark_summary as stock_research_benchmark_summary,
    create_job as create_stock_research_job,
    get_job as get_stock_research_job,
    get_report as get_stock_research_report,
    init_schema as init_stock_research_schema,
    list_reports as list_stock_research_reports,
    quota_status as stock_research_quota_status,
    recover_jobs as recover_stock_research_jobs,
    record_benchmark_result as record_stock_research_benchmark_result,
    retry_job as retry_stock_research_job,
)


BASE_DIR = Path(__file__).resolve().parents[2]
UPLOAD_DIR = BASE_DIR / "work" / "api_uploads"
FEEDBACK_UPLOAD_DIR = UPLOAD_DIR / "feedback"
FEEDBACK_IMAGE_MAX_BYTES = 5 * 1024 * 1024
REPORT_DIR = BASE_DIR / "outputs" / "api_reports"
MARKET_DAY_REPORT_DIR = BASE_DIR / "outputs" / "market_day_reports"
AI_RESEARCH_REPORT_DIR = BASE_DIR / "outputs" / "ai_research_reports"
CACHE_DB = BASE_DIR / "work" / "real_trade_review_cache.sqlite"
ALERT_PLANS = BASE_DIR / "work" / "alert_plans.json"
VOICE_SETTINGS_PATH = BASE_DIR / "work" / "watch_voice_settings.json"
WATCH_AUDIO_DIR = BASE_DIR / "work" / "tts"
WATCH_SEEN_EVENTS = BASE_DIR / "work" / "watch_seen_events.json"
WEBHOOK_EVENTS_PATH = BASE_DIR / "work" / "webhook_events.jsonl"
AUCTION_STRENGTH_PATH = BASE_DIR / "work" / "auction_strength_reports.jsonl"
AUCTION_TOP1_PERFORMANCE_PATH = BASE_DIR / "work" / "auction_top1_performance.jsonl"
API_ERROR_LOG = BASE_DIR / "work" / "api_errors.log"
UPDATE_EMAIL_QUEUE_WAKE = threading.Event()
UPDATE_EMAIL_WORKER_COUNT = 4
AUTH_DB = BASE_DIR / "work" / "auth.sqlite"
CN_TZ = ZoneInfo("Asia/Shanghai")
MARKET_BREADTH_INTERNAL_URL = os.getenv("MARKET_BREADTH_INTERNAL_URL", "http://market-breadth:3211").rstrip("/")
MARKET_BREADTH_BILLING_COST = 2
MAX_SEEN_EVENTS = 2048
REPORT_MANIFEST_NAME = "report_manifest.json"
REPORT_STATUS_NAME = "report_status.json"
RESEARCH_PRESENTER_NAME = "research_presenter_data.json"
RESEARCH_DEBUG_NAME = "research_debug_data.json"
MARKET_DAY_REPORT_NAME = "market_day_report.json"
AI_RESEARCH_REPORT_NAME = "ai_research_report.json"
DATED_REPORT_RETENTION_DAYS = 5
_dated_report_retention_lock = threading.RLock()

AI_RESEARCH_SCHEMA_VERSION = 2
AI_RESEARCH_BEGINNER_STANCES = {"observe", "cautious", "stand_aside"}
AI_RESEARCH_BEGINNER_TIMES = ("09:25", "09:35", "10:30")
AI_RESEARCH_BEGINNER_FORBIDDEN_TERMS = (
    "扩散", "回流", "承接", "弱转强", "宽度", "拥挤度",
)
AI_RESEARCH_BEGINNER_FORBIDDEN_ADVICE = (
    "买入", "卖出", "建仓", "加仓", "减仓", "满仓", "仓位",
    "目标价", "收益率", "保证上涨", "稳赚", "必涨",
)

MARKET_DAY_SCHEMA_VERSION = 2
MARKET_DAY_BEGINNER_STANCES = {"observe", "cautious", "stand_aside"}
MARKET_DAY_BEGINNER_TIMES = ("09:25", "09:35", "10:30")
MARKET_DAY_BEGINNER_FORBIDDEN_TERMS = (
    "\u5f3a\u4fee\u590d",
    "\u6269\u6563",
    "\u56de\u6d41",
    "\u627f\u63a5",
    "\u5f31\u8f6c\u5f3a",
    "\u5bbd\u5ea6",
    "\u62e5\u6324\u5ea6",
    "\u664b\u7ea7\u7387",
    "\u9ad8\u4f4d\u8d1f\u53cd\u9988",
)
MARKET_DAY_BEGINNER_FORBIDDEN_SCORE_PHRASES = (
    "\u6392\u540d",
    "\u699c\u5355",
    "\u7b2c\u4e00\u540d",
    "\u8bc4\u5206",
    "\u6253\u5206",
    "\u5206\u6570",
    "\u80dc\u7387",
    "\u6982\u7387",
    "\u8bc4\u7ea7",
    "\u6700\u5f3a\u80a1",
    "\u5f3a\u52bf\u80a1",
    "\u4e2a\u80a1\u699c",
)
MARKET_DAY_BEGINNER_FORBIDDEN_STOCK_PHRASES = (
    "\u4e70\u8c01",
    "\u63a8\u8350",
    "\u9f99\u5934\u80a1",
)
MARKET_DAY_BEGINNER_FORBIDDEN_COMPANY_SUFFIXES = (
    "\u80a1\u4efd",
    "\u79d1\u6280",
    "\u836f\u4e1a",
    "\u7535\u5b50",
    "\u7535\u6c14",
    "\u901a\u4fe1",
    "\u7cbe\u5bc6",
    "\u8bc1\u5238",
    "\u94f6\u884c",
    "\u96c6\u56e2",
    "\u6750\u6599",
    "\u6c7d\u8f66",
    "\u80fd\u6e90",
)
MARKET_DAY_BEGINNER_SCORE_REGEXES = (
    re.compile(r"\d+(?:\.\d+)?\s*/\s*10"),
    re.compile(r"\d+(?:\.\d+)?\s*\u5206"),
)
MARKET_DAY_BEGINNER_STOCK_CODE_RE = re.compile(r"\b\d{6}\b")
MARKET_DAY_BEGINNER_COMPANY_NAME_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z]{2,12}(?:"
    + "|".join(MARKET_DAY_BEGINNER_FORBIDDEN_COMPANY_SUFFIXES)
    + r")"
)
BEGINNER_GENERIC_TOPIC_MARKERS = (
    "\u5e02\u573a",
    "\u6307\u6570",
    "\u60c5\u7eea",
    "\u65b9\u5411",
    "\u677f\u5757",
    "\u9898\u6750",
    "\u4e3b\u7ebf",
    "\u5907\u9009",
    "\u6210\u4ea4",
    "\u91cf\u80fd",
    "\u524d\u6392",
    "\u540e\u6392",
    "\u6743\u91cd",
    "\u6210\u957f",
    "\u79d1\u6280",
    "\u786c\u4ef6",
    "\u8bbe\u5907",
    "\u901a\u4fe1",
    "\u534a\u5bfc\u4f53",
    "\u7535\u7f51",
    "\u50a8\u80fd",
    "\u9ec4\u91d1",
    "\u533b\u836f",
    "\u6d88\u8d39",
    "\u6559\u80b2",
    "\u8f6f\u4ef6",
    "\u5730\u4ea7",
    "\u94f6\u884c",
    "\u8bc1\u5238",
    "\u65e9\u76d8",
    "\u5c3e\u76d8",
    "\u5f00\u76d8",
    "\u56de\u843d",
    "\u7a33\u4f4f",
    "\u9ad8\u5f00",
    "\u4f4e\u5f00",
    "\u8fd9\u79cd",
    "\u5171\u540c",
)
BEGINNER_STOCK_NAME_CONTEXT_RE = re.compile(
    r"(?:\u770b|\u76ef|\u5173\u6ce8|\u89c2\u5bdf|\u5148\u770b|\u53ea\u770b|"
    r"\u4f18\u5148\u770b|\u8ddf\u8e2a)\s*([\u4e00-\u9fff]{2,6})(?:\u4f1a\u4e0d\u4f1a|"
    r"\u80fd\u4e0d\u80fd|\u662f\u5426|\u7ee7\u7eed|\u8868\u73b0|\u8d70\u5f3a|"
    r"\u8d70\u5f31|\u4e0a\u6da8|\u4e0b\u8dcc)"
)
BEGINNER_SHORT_STOCK_ALIAS_RE = re.compile(
    r"(?:(?:\u660e\u5929|\u5982\u679c|\u8981\u662f|\u82e5)\s*"
    r"(?P<prefix>[\u4e00-\u9fff]{2,4})(?:\u4f1a\u4e0d\u4f1a|\u80fd\u4e0d\u80fd|\u662f\u5426))|"
    r"(?:(?P<suffix>[\u4e00-\u9fff]{2,4})(?:\u5982\u679c|\u8981\u662f|\u82e5)"
    r"(?:\u7ee7\u7eed)?(?:\u5f3a|\u5f31|\u8d70\u5f3a|\u8d70\u5f31|\u4e0a\u6da8|\u4e0b\u8dcc))"
)

def normalize_research_model_tier(value: object = None) -> str:
    # The detailed report tier is disabled. Always normalize requests from
    # current and legacy clients to the supported standard report pipeline.
    return "standard"


def _audited_client_ip(x_forwarded_for: str, fallback: str = "") -> str:
    """Use the proxy-appended final hop, not a client-controlled first hop."""
    hops = [part.strip() for part in (x_forwarded_for or "").split(",") if part.strip()]
    return hops[-1] if hops else (fallback or "")


class SingleInstanceThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class AIResearchPayloadError(ValueError):
    """A v2 AI research payload that is structurally unsafe to publish."""


class MarketDayPayloadError(ValueError):
    """A v2 market day payload that is structurally unsafe to publish."""


class TradeReviewHandler(BaseHTTPRequestHandler):
    server_version = "TradeReviewAgent/0.2"

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        self._begin_request()
        path = self._request_path()
        try:
            if path == "/api/health":
                self._json({"status": "ok"})
                return
            if path == "/api/legal/registration-agreement":
                self._json(registration_agreement_payload(), cache_control="no-store")
                return
            if path == "/api/auth/me":
                self._auth_me()
                return
            if path == "/api/admin/dashboard":
                self._admin_dashboard()
                return
            if path == "/api/admin/users":
                self._admin_users()
                return
            if path == "/api/admin/orders":
                self._admin_orders()
                return
            if path == "/api/admin/feedback":
                self._admin_feedback()
                return
            if re.fullmatch(r"/api/admin/feedback/\d+/attachment", path):
                self._admin_feedback_attachment(path)
                return
            if path == "/api/admin/stock-research/jobs":
                self._admin_stock_research_jobs()
                return
            if path == "/api/admin/stock-research/benchmark":
                self._admin_stock_research_benchmark()
                return
            if re.fullmatch(r"/api/admin/stock-research/jobs/sr-[a-f0-9]+", path):
                self._admin_stock_research_job_detail(path)
                return
            if path == "/api/public/membership/plans":
                self._public_membership_plans()
                return
            if path == "/api/public/credits/catalog":
                self._public_credit_catalog()
                return
            if path == "/api/update-notices/latest":
                self._latest_update_notice()
                return
            if path == "/api/update-notices/pending":
                self._pending_update_notices()
                return
            if path == "/api/admin/update-notices":
                self._admin_update_notices()
                return
            if path == "/api/admin/emails":
                self._admin_emails()
                return
            if path == "/api/admin/email-provider":
                self._admin_email_provider_status()
                return
            if path == "/api/admin/email-provider/outlook/callback":
                self._admin_outlook_callback()
                return
            if re.fullmatch(r"/api/admin/emails/(update_notice|daily_top5|daily_top5_close|market_day|ai_research)/\d+/deliveries", path):
                self._admin_email_deliveries(path)
                return
            if re.fullmatch(r"/api/admin/emails/(update_notice|daily_top5|daily_top5_close|market_day|ai_research)/\d+", path):
                self._admin_email_detail(path)
                return
            if path == "/api/pay/packages":
                self._pay_packages()
                return
            if path == "/api/pay/membership/plans":
                self._membership_plans()
                return
            if path == "/api/pay/credits/orders/latest":
                self._latest_credit_order()
                return
            if path == "/api/pay/membership/orders/latest":
                self._latest_membership_order()
                return
            if path == "/api/pay/membership/orders":
                user = self._require_user()
                self._json(membership_order_history(AUTH_DB, user_id=int(user["id"]), before=self._query_int("before", default=0)))
                return
            if path.startswith("/api/orders/"):
                self._get_order(path)
                return
            if path == "/api/reports":
                self._list_reports()
                return
            if path == "/api/market-day/reports":
                self._list_market_day_reports()
                return
            if path == "/api/ai-research/reports":
                self._list_ai_research_reports()
                return
            if path == "/api/stock-research/reports":
                self._stock_research_reports()
                return
            if path == "/api/market-breadth/access":
                self._market_breadth_access()
                return
            if path == "/api/market-breadth/state":
                self._market_breadth_state()
                return
            if re.fullmatch(r"/api/stock-research/jobs/sr-[a-f0-9]+/status", path):
                self._stock_research_job_status(path)
                return
            if re.fullmatch(r"/api/stock-research/reports/report-[a-f0-9]+", path):
                self._stock_research_report(path)
                return
            if path == "/api/webhooks":
                self._list_webhooks()
                return
            if path == "/api/auction-strength/performance":
                self._auction_strength_performance()
                return
            if path == "/api/auction-strength":
                self._list_auction_strength_reports()
                return
            if path.startswith("/api/market-day/reports/"):
                self._serve_market_day_report(path)
                return
            if path.startswith("/api/ai-research/reports/"):
                self._serve_ai_research_report(path)
                return
            if path.startswith("/api/reports/"):
                self._serve_report(path)
                return
            if path == "/api/watch/plans":
                self._list_watch_plans()
                return
            if path == "/api/watch/voice-settings":
                settings = load_voice_settings(VOICE_SETTINGS_PATH)
                self._json(voice_settings_payload(settings))
                return
            if path.startswith("/api/watch/audio/"):
                self._serve_watch_audio(path)
                return
            self._json({"error": "not found"}, status=404)
        except AuthError as exc:
            self._json({"error": exc.message}, status=exc.status)
        except Exception as exc:
            self._send_error(exc)

    def do_POST(self) -> None:
        self._begin_request()
        path = self._request_path()
        try:
            if path == "/api/auth/register":
                self._auth_register()
                return
            if path == "/api/auth/login":
                self._auth_login()
                return
            if path == "/api/auth/send-code":
                self._auth_send_code()
                return
            if path == "/api/auth/send-email-code":
                self._auth_send_email_code()
                return
            if path in {"/api/auth/password-reset/code", "/api/auth/password-reset"}:
                payload = self._read_json_body()
                email = str(payload.get("email") or "")
                if path.endswith("/code"):
                    self._json(send_password_reset_code(AUTH_DB, email=email, ip=self._client_ip()))
                else:
                    self._json(reset_user_password(AUTH_DB, email=email, code=str(payload.get("email_code") or ""),
                                                   password=str(payload.get("password") or "")))
                return
            if path == "/api/auth/email-binding/code":
                self._auth_email_binding_code()
                return
            if path == "/api/auth/email-binding":
                self._auth_email_binding()
                return
            if path == "/api/auth/password-register":
                self._auth_password_register()
                return
            if path == "/api/auth/password-login":
                self._auth_password_login()
                return
            if path == "/api/auth/admin-login":
                self._auth_admin_login()
                return
            if path == "/api/auth/logout":
                self._auth_logout()
                return
            if path == "/api/auth/email-preferences":
                self._auth_email_preferences()
                return
            if path == "/api/stock-research/jobs":
                self._create_stock_research_job()
                return
            if path == "/api/admin/stock-research/benchmark":
                self._admin_record_stock_research_benchmark()
                return
            if path.startswith("/api/update-notices/") and path.endswith("/ack"):
                self._acknowledge_update_notice(path)
                return
            if path == "/api/feedback":
                self._submit_feedback()
                return
            if path == "/api/orders":
                self._create_order()
                return
            if path == "/api/pay/alipay/precreate":
                self._alipay_precreate()
                return
            if path == "/api/pay/jinshuju/checkout":
                self._jinshuju_checkout()
                return
            if path == "/api/pay/membership/orders":
                self._create_membership_order()
                return
            if path == "/api/pay/credits/orders":
                self._create_credit_order()
                return
            if path.startswith("/api/pay/credits/orders/"):
                self._submit_credit_payment(path)
                return
            if path.startswith("/api/pay/membership/orders/"):
                self._submit_membership_payment(path)
                return
            if path == "/api/pay/alipay/notify":
                self._alipay_notify()
                return
            if path == "/api/pay/jinshuju/notify":
                self._jinshuju_notify()
                return
            if path.startswith("/api/admin/feedback/"):
                self._admin_review_feedback(path)
                return
            if path.startswith("/api/admin/orders/"):
                self._admin_order_action(path)
                return
            if path == "/api/admin/memberships/manual-grant":
                self._admin_manual_grant_membership()
                return
            if path == "/api/admin/credits/grant-all":
                self._admin_grant_all_user_credits()
                return
            if path.startswith("/api/admin/users/"):
                self._admin_user_action(path)
                return
            if re.fullmatch(r"/api/admin/stock-research/jobs/sr-[a-f0-9]+/retry", path):
                self._admin_retry_stock_research_job(path)
                return
            if path == "/api/admin/update-notices" or path.startswith("/api/admin/update-notices/"):
                self._admin_update_notice_action(path)
                return
            if path.startswith("/api/admin/update-email-campaigns/"):
                self._admin_retry_update_email_campaign(path)
                return
            if path.startswith("/api/admin/daily-top5-email-campaigns/"):
                self._admin_retry_daily_top5_email_campaign(path)
                return
            if path.startswith("/api/admin/daily-top5-close-email-campaigns/"):
                self._admin_retry_daily_top5_close_email_campaign(path)
                return
            if path.startswith("/api/admin/ai-report-email-campaigns/"):
                self._admin_retry_ai_report_email_campaign(path)
                return
            if path == "/api/admin/email-provider/outlook/connect":
                self._admin_outlook_connect()
                return
            if path == "/api/admin/email-provider/outlook/disconnect":
                self._admin_outlook_disconnect()
                return
            if path == "/api/admin/email-provider/outlook/poll":
                self._admin_outlook_poll()
                return
            if path == "/api/admin/email-provider/select":
                self._admin_email_provider_select()
                return
            if path == "/api/admin/email-provider/test":
                self._admin_email_provider_test()
                return
            if path == "/api/reports":
                self._create_reports()
                return
            if path.startswith("/api/reports/"):
                self._ack_report(path)
                return
            if path == "/api/market-day/reports":
                self._create_market_day_report()
                return
            if path == "/api/market-day/reports/push":
                self._receive_market_day_report_push()
                return
            if path == "/api/ai-research/reports":
                self._receive_ai_research_report()
                return
            if path.startswith("/api/ai-research/reports/"):
                self._ack_ai_research_report(path)
                return
            if path.startswith("/api/market-day/reports/"):
                self._ack_market_day_report(path)
                return
            if path == "/api/auction-strength/ack":
                self._ack_auction_strength_report()
                return
            if path == "/api/market-breadth/ack":
                self._ack_market_breadth()
                return
            if path == "/api/webhooks":
                self._receive_webhook()
                return
            if path == "/api/auction-strength":
                self._receive_auction_strength_report()
                return
            if path == "/api/watch/plans":
                self._create_watch_plan()
                return
            if path == "/api/watch/plans/clear":
                self._clear_watch_plans()
                return
            if path == "/api/watch/poll":
                self._poll_watch_plans()
                return
            if path == "/api/watch/ocr":
                self._extract_watch_form_ocr()
                return
            if path == "/api/watch/voice-settings":
                self._save_watch_voice_settings()
                return
            if path == "/api/watch/voice-preview":
                self._preview_watch_voice()
                return
            self._json({"error": "not found"}, status=404)
        except AuthError as exc:
            self._json({"error": exc.message}, status=exc.status)
        except (AIResearchPayloadError, MarketDayPayloadError) as exc:
            self._send_error(exc, status=422)
        except ValueError as exc:
            self._send_error(exc, status=400)
        except Exception as exc:
            self._send_error(exc)

    def _create_reports(self) -> None:
        user = self._require_user()
        current_user = ensure_feature_credit_available(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="review_report",
            ip=self._client_ip(),
        )
        self._pending_user = current_user
        self._report_user_id = int(user["id"])
        self._create_reports_resilient()

    def _ack_report(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 5 or parts[4] != "ack":
            self._json({"error": "not found"}, status=404)
            return
        user = self._require_user()
        run_id = parts[3]
        run_dir = REPORT_DIR / run_id
        manifest = _recover_report_manifest(run_id, run_dir)
        if not manifest or not manifest.get("reports"):
            self._json({"error": "复盘报告尚未生成成功，暂不扣次数"}, status=409)
            return

        status_payload = _read_report_status_payload(run_dir) or _report_status_payload(run_id, status="done", stage="done")
        owner_id = int(status_payload.get("user_id") or 0)
        if not owner_id:
            self._json({"error": "report not found"}, status=404)
            return
        if owner_id and owner_id != int(user["id"]) and user.get("role") != "admin":
            raise AuthError("只能确认扣除自己生成的 AI 复盘次数", 403)

        updated_user = consume_feature_credit_once(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="review_report",
            ip=self._client_ip(),
            related_id=run_id,
        )
        status_payload.update(manifest)
        status_payload.update(
            {
                "run_id": run_id,
                "status": "done",
                "stage": "done",
                "status_url": f"/api/reports/{run_id}/status",
                "billing_status": "charged",
                "charged_at": datetime.now(CN_TZ).isoformat(),
                "user_id": owner_id,
                "user": updated_user,
            }
        )
        _write_report_status_payload(run_dir, status_payload)
        self._json({"ok": True, "billing_status": "charged", "user": updated_user})

    def _list_reports(self) -> None:
        user = self._require_user()
        limit = 30
        query = urlparse(self.path).query
        for part in query.split("&"):
            key, _, value = part.partition("=")
            if key == "limit":
                try:
                    limit = max(1, min(100, int(value)))
                except ValueError:
                    limit = 30
        self._json({"reports": _recent_report_summaries(limit=limit, user_id=int(user["id"]))})

    def _list_watch_plans(self) -> None:
        user = self._require_user()
        plans = _watch_plans_for_user(load_plans(ALERT_PLANS), user_id=int(user["id"]))
        self._json({"plans": [_plan_payload(plan) for plan in plans]})

    def _create_market_day_report(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        market_date = normalize_market_date(str(payload.get("market_date") or "").strip() or None)
        run_id = f"{market_date.replace('-', '')}_{datetime.now(CN_TZ).strftime('%H%M%S')}_{uuid4().hex[:6]}"
        run_dir = MARKET_DAY_REPORT_DIR / run_id
        current_user = ensure_feature_credit_available(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="market_day_report",
            ip=self._client_ip(),
            related_id=run_id,
        )
        request_id = getattr(self, "_request_id", "") or uuid4().hex
        status_payload = _market_day_status_payload(run_id, status="queued", stage="queued", request_id=request_id)
        status_payload["market_date"] = market_date
        status_payload["user_id"] = int(user["id"])
        status_payload["billing_status"] = "pending_generation"
        status_payload["estimated_seconds"] = 90
        _write_market_day_status_payload(run_dir, status_payload)
        _start_market_day_generation_task(
            run_id=run_id,
            run_dir=run_dir,
            market_date=market_date,
            request_id=request_id,
            user_id=int(user["id"]),
        )
        response = _market_day_status_payload(run_id, status="queued", stage="queued", request_id=request_id)
        response["market_date"] = market_date
        response["user"] = current_user
        response["billing_status"] = "pending_generation"
        response["estimated_seconds"] = 90
        self._json(response, status=202)

    def _ack_market_day_report(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 6 or parts[5] != "ack":
            self._json({"error": "not found"}, status=404)
            return
        user = self._require_user()
        run_id = parts[4]
        run_dir = MARKET_DAY_REPORT_DIR / run_id
        report_path = run_dir / MARKET_DAY_REPORT_NAME
        if not report_path.exists() or not report_path.is_file():
            self._json({"error": "当日行情报告尚未生成，暂不扣次数"}, status=409)
            return

        report = _read_json_file(report_path)
        report_date = _market_day_report_date(report)
        if report_date and not _is_today_report_date(report_date):
            self._json({"ok": True, "billing_status": "free_history", "user": user})
            return

        status_payload = _read_market_day_status_payload(run_dir) or _market_day_status_payload(run_id, status="done", stage="done")
        owner_id = int(status_payload.get("user_id") or 0)
        if not bool(status_payload.get("ownerless")) and owner_id and owner_id != int(user["id"]) and user.get("role") != "admin":
            raise AuthError("只能确认扣除自己生成的当日行情复盘次数", 403)

        updated_user = consume_feature_credit_once(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="market_day_report",
            ip=self._client_ip(),
            related_id=run_id,
        )
        if bool(status_payload.get("ownerless")):
            status_payload.update(
                {
                    "run_id": run_id,
                    "status": "done",
                    "stage": "done",
                    "status_url": f"/api/market-day/reports/{run_id}/status",
                    "report_url": f"/api/market-day/reports/{run_id}/{MARKET_DAY_REPORT_NAME}",
                    "billing_status": "ready_to_charge",
                }
            )
            status_payload.pop("charged_at", None)
            status_payload.pop("user_id", None)
            status_payload.pop("user", None)
            status_payload.pop("report", None)
            _write_market_day_status_payload(run_dir, status_payload)
            self._json({"ok": True, "billing_status": "charged", "user": updated_user})
            return
        status_payload.update(
            {
                "run_id": run_id,
                "status": "done",
                "stage": "done",
                "status_url": f"/api/market-day/reports/{run_id}/status",
                "report_url": f"/api/market-day/reports/{run_id}/{MARKET_DAY_REPORT_NAME}",
                "billing_status": "charged",
                "charged_at": datetime.now(CN_TZ).isoformat(),
                "user_id": owner_id or int(user["id"]),
            }
        )
        status_payload["report"] = report
        status_payload["user"] = updated_user
        _write_market_day_status_payload(run_dir, status_payload)
        _prune_market_day_reports()
        self._json({"ok": True, "billing_status": "charged", "user": updated_user})

    def _receive_market_day_report_push(self) -> None:
        expected = str(os.getenv("MARKET_DAY_WEBHOOK_SECRET") or os.getenv("WEBHOOK_SECRET") or "").strip()
        provided = self.headers.get("x-market-day-secret", "").strip()
        _assert_market_day_push_secret(expected=expected, provided=provided)

        report = _market_day_report_from_push_payload(
            self._read_json_body(),
            request_id=getattr(self, "_request_id", ""),
        )
        run_id = report["run_id"]
        run_dir = MARKET_DAY_REPORT_DIR / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / MARKET_DAY_REPORT_NAME).write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        status_payload = _market_day_status_payload(
            run_id,
            status="done",
            stage="received",
            request_id=getattr(self, "_request_id", ""),
        )
        status_payload.update(
            {
                "market_date": report["market_date"],
                "source": "codex_push",
                "ownerless": True,
                "billing_status": "ready_to_charge",
                "received_at": report["received_at"],
            }
        )
        _write_market_day_status_payload(run_dir, status_payload)
        _prune_market_day_reports()
        email_campaign = None
        if _is_today_report_date(report["market_date"]):
            try:
                email_campaign = create_ai_report_email_campaign(
                    AUTH_DB, report_type="market_day", report=report
                )
                UPDATE_EMAIL_QUEUE_WAKE.set()
            except Exception as exc:
                _write_api_error(
                    request_id=getattr(self, "_request_id", uuid4().hex),
                    method=self.command,
                    path=self._request_path(),
                    run_id=run_id,
                    stage="market_day_email_campaign",
                    exc=exc,
                    recovered=True,
                )
        self._json(
            {
                "ok": True,
                "success": True,
                "stored": True,
                "run_id": run_id,
                "market_date": report["market_date"],
                "status": "done",
                "source": "codex_push",
                "report_url": f"/api/market-day/reports/{run_id}/{MARKET_DAY_REPORT_NAME}",
                "email_campaign": email_campaign,
            },
            status=202,
        )

    def _list_market_day_reports(self) -> None:
        user = self._require_user()
        selected_date = _selected_report_date(self.path)
        reports = _recent_market_day_report_summaries(limit=1, report_date=selected_date)
        self._json(_dated_report_list_payload(
            reports=reports,
            selected_date=selected_date,
            available_dates=_available_market_day_dates(),
            user=user,
            feature="market_day_report",
            billing_cost=1,
        ))

    def _list_ai_research_reports(self) -> None:
        user = self._require_user()
        selected_date = _selected_report_date(self.path)
        reports = _recent_ai_research_report_summaries(limit=1, report_date=selected_date)
        self._json(_dated_report_list_payload(
            reports=reports,
            selected_date=selected_date,
            available_dates=_available_ai_research_dates(),
            user=user,
            feature="ai_research_view",
            billing_cost=2,
        ))

    def _ack_ai_research_report(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 6 or parts[5] != "ack":
            self._json({"error": "not found"}, status=404)
            return
        user = self._require_user()
        run_id = unquote(parts[4]).strip()
        run_dir = AI_RESEARCH_REPORT_DIR / run_id
        report_path = run_dir / AI_RESEARCH_REPORT_NAME
        if not report_path.exists() or not report_path.is_file():
            self._json({"error": "研报尚未生成成功，暂不扣次数"}, status=409)
            return
        report = _read_json_file(report_path)
        report_date = _ai_research_report_date(report)
        if report_date and not _is_today_report_date(report_date):
            self._json({"ok": True, "billing_status": "free_history", "user": user, "report": report})
            return
        updated_user = consume_feature_credit_once(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="ai_research_view",
            ip=self._client_ip(),
            related_id=run_id,
            credits=2,
        )
        self._json({"ok": True, "billing_status": "charged", "user": updated_user, "report": report})

    def _receive_ai_research_report(self) -> None:
        _assert_webhook_secret(
            expected=os.getenv("AI_RESEARCH_WEBHOOK_SECRET", os.getenv("WEBHOOK_SECRET", "")),
            header_value=self.headers.get("x-ai-research-secret", "") or self.headers.get("x-webhook-secret", ""),
            query=urlparse(self.path).query,
        )
        payload = self._read_json_body()
        report = _ai_research_report_from_payload(
            payload=payload,
            headers={key.lower(): value for key, value in self.headers.items()},
            source_ip=self._client_ip(),
            request_id=getattr(self, "_request_id", ""),
        )
        run_id = str(report.get("run_id") or "").strip()
        run_dir = AI_RESEARCH_REPORT_DIR / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / AI_RESEARCH_REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        status_payload = _ai_research_status_payload(run_id, status="done", stage="received", request_id=getattr(self, "_request_id", ""))
        status_payload["report"] = report
        _write_ai_research_status_payload(run_dir, status_payload)
        _prune_ai_research_reports()
        email_campaign = None
        if _is_today_report_date(report["research_date"]):
            try:
                email_campaign = create_ai_report_email_campaign(
                    AUTH_DB, report_type="ai_research", report=report
                )
                UPDATE_EMAIL_QUEUE_WAKE.set()
            except Exception as exc:
                _write_api_error(
                    request_id=getattr(self, "_request_id", uuid4().hex),
                    method=self.command,
                    path=self._request_path(),
                    run_id=run_id,
                    stage="ai_research_email_campaign",
                    exc=exc,
                    recovered=True,
                )
        self._json(
            {
                "ok": True,
                "success": True,
                "stored": True,
                "run_id": run_id,
                "research_date": report["research_date"],
                "status": "done",
                "report": _ai_research_public_report(report),
                "email_campaign": email_campaign,
            },
            status=202,
        )

    def _list_webhooks(self) -> None:
        limit = 30
        query = urlparse(self.path).query
        for part in query.split("&"):
            key, _, value = part.partition("=")
            if key == "limit":
                try:
                    limit = max(1, min(200, int(value)))
                except ValueError:
                    limit = 30
        events = _recent_webhook_events(WEBHOOK_EVENTS_PATH, limit=limit)
        self._json({"events": events, "count": len(events), "total": _webhook_event_count(WEBHOOK_EVENTS_PATH)})

    def _receive_webhook(self) -> None:
        _assert_webhook_secret(
            expected=os.getenv("WEBHOOK_SECRET", ""),
            header_value=self.headers.get("x-webhook-secret", ""),
            query=urlparse(self.path).query,
        )
        event = _webhook_event_from_request(
            payload=self._read_webhook_payload(),
            headers={key.lower(): value for key, value in self.headers.items()},
            source_ip=self._client_ip(),
            request_id=getattr(self, "_request_id", ""),
        )
        _append_webhook_event(WEBHOOK_EVENTS_PATH, event)
        self._json({"ok": True, "event": _webhook_public_event(event)}, status=202)

    def _auction_strength_performance(self) -> None:
        self._json(
            auction_top1_performance_payload(
                performance_path=AUCTION_TOP1_PERFORMANCE_PATH,
                auction_reports_path=AUCTION_STRENGTH_PATH,
                cache_db=CACHE_DB,
            )
        )

    def _list_auction_strength_reports(self) -> None:
        user = self._require_user()
        limit = 20
        trade_date = ""
        query = urlparse(self.path).query
        for part in query.split("&"):
            key, _, value = part.partition("=")
            if key == "limit":
                try:
                    limit = max(1, min(100, int(value)))
                except ValueError:
                    limit = 20
            if key == "date":
                raw_trade_date = unquote(value).strip()
                if raw_trade_date:
                    try:
                        trade_date = normalize_market_date(raw_trade_date)
                    except ValueError:
                        self._json({"error": "invalid date, expected YYYY-MM-DD"}, status=400)
                        return
        reports = _recent_auction_strength_reports(AUCTION_STRENGTH_PATH, limit=limit, trade_date=trade_date)
        total = _auction_strength_report_count(AUCTION_STRENGTH_PATH, trade_date=trade_date)
        if not reports:
            self._json(
                {
                    "latest": None,
                    "reports": [],
                    "count": 0,
                    "total": total,
                    "billing_status": "no_data",
                    "billing_cost": 0,
                    "billing_trade_date": trade_date,
                    "user": user,
                }
            )
            return
        billing_trade_date = trade_date or str(reports[0].get("trade_date") or "").strip()
        if not _is_today_trade_date(billing_trade_date):
            self._json(
                {
                    "latest": reports[0],
                    "reports": reports,
                    "count": len(reports),
                    "total": total,
                    "billing_status": "free_history",
                    "close_result": get_top5_close_result(AUTH_DB, billing_trade_date),
                    "billing_cost": 0,
                    "billing_trade_date": billing_trade_date,
                    "user": user,
                }
            )
            return
        already_paid = has_feature_access(
            AUTH_DB, user_id=int(user["id"]), feature="auction_strength_view", related_id=billing_trade_date
        )
        visible_reports = reports if already_paid else [_auction_strength_report_summary(report) for report in reports]
        self._json(
            {
                "latest": visible_reports[0],
                "reports": visible_reports,
                "count": len(reports),
                "total": total,
                "billing_status": "charged" if already_paid else "pending_view",
                "close_result": get_top5_close_result(AUTH_DB, billing_trade_date) if already_paid else None,
                "billing_cost": 0 if already_paid else 2,
                "billing_trade_date": billing_trade_date,
                "user": user,
            }
        )

    def _ack_auction_strength_report(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        trade_date = normalize_market_date(str(payload.get("trade_date") or "").strip() or None)
        reports = _recent_auction_strength_reports(AUCTION_STRENGTH_PATH, limit=1, trade_date=trade_date)
        if not reports:
            self._json({"error": "所选日期暂无竞价分析，暂不扣次数"}, status=409)
            return
        if not _is_today_trade_date(trade_date):
            self._json({"ok": True, "billing_status": "free_history", "billing_trade_date": trade_date, "user": user})
            return
        updated_user = consume_feature_credit_once(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="auction_strength_view",
            ip=self._client_ip(),
            related_id=trade_date,
        )
        self._json({"ok": True, "billing_status": "charged", "billing_trade_date": trade_date, "user": updated_user})

    def _market_breadth_access(self) -> None:
        user = self._require_user()
        billing_date = datetime.now(CN_TZ).date().isoformat()
        self._json(_market_breadth_access_payload(user=user, billing_date=billing_date))

    def _ack_market_breadth(self) -> None:
        user = self._require_user()
        billing_date = datetime.now(CN_TZ).date().isoformat()
        # Availability is checked before the idempotent charge. A stopped or
        # not-yet-ready breadth service must never consume a user's credits.
        _fetch_market_breadth_state()
        updated_user = consume_feature_credit_once(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="market_breadth_view",
            ip=self._client_ip(),
            related_id=f"market-breadth:{billing_date}",
        )
        self._json(_market_breadth_access_payload(user=updated_user, billing_date=billing_date))

    def _market_breadth_state(self) -> None:
        user = self._require_user()
        billing_date = datetime.now(CN_TZ).date().isoformat()
        related_id = f"market-breadth:{billing_date}"
        if not has_feature_access(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="market_breadth_view",
            related_id=related_id,
        ):
            raise AuthError("请先确认查看市场真实强弱，本次需要 2 次使用机会", 402)
        self._json(_fetch_market_breadth_state(), cache_control="no-store")

    def _receive_auction_strength_report(self) -> None:
        _assert_webhook_secret(
            expected=os.getenv("AUCTION_STRENGTH_SECRET", os.getenv("WEBHOOK_SECRET", "")),
            header_value=self.headers.get("x-auction-strength-secret", "") or self.headers.get("x-webhook-secret", ""),
            query=urlparse(self.path).query,
        )
        payload = self._read_json_body()
        report = _auction_strength_report_from_payload(
            payload=payload,
            source_ip=self._client_ip(),
            request_id=getattr(self, "_request_id", ""),
        )
        _append_webhook_event(AUCTION_STRENGTH_PATH, report)
        public_report = _auction_strength_public_report(report)
        email_campaign = None
        close_email_campaign = None
        if _is_today_trade_date(
            str(public_report.get("trade_date") or "")
        ) and _auction_strength_report_is_complete(public_report):
            try:
                email_campaign = create_daily_top5_email_campaign(AUTH_DB, report=public_report)
            except Exception as exc:
                _write_api_error(
                    request_id=getattr(self, "_request_id", uuid4().hex),
                    method=self.command,
                    path=self._request_path(),
                    run_id=str(report.get("id") or ""),
                    stage="daily_top5_email_campaign",
                    exc=exc,
                    recovered=True,
                )
            try:
                close_email_campaign = create_daily_top5_close_email_campaign(AUTH_DB, report=public_report)
            except Exception as exc:
                _write_api_error(
                    request_id=getattr(self, "_request_id", uuid4().hex),
                    method=self.command,
                    path=self._request_path(),
                    run_id=str(report.get("id") or ""),
                    stage="daily_top5_close_email_campaign",
                    exc=exc,
                    recovered=True,
                )
            if email_campaign is not None or close_email_campaign is not None:
                UPDATE_EMAIL_QUEUE_WAKE.set()
        self._json(
            {
                "ok": True,
                "report": public_report,
                "email_campaign": email_campaign,
                "close_email_campaign": close_email_campaign,
            },
            status=202,
        )

    def _auth_register(self) -> None:
        raise AuthError("手机号注册已关闭，请使用邮箱注册。", 410)

    def _auth_login(self) -> None:
        raise AuthError("手机号登录已关闭，请使用账号名或邮箱密码登录。", 410)

    def _auth_password_register(self) -> None:
        payload = self._read_json_body()
        result = register_password_user(
            AUTH_DB,
            username=str(payload.get("username") or ""),
            email=str(payload.get("email") or ""),
            password=str(payload.get("password") or ""),
            email_code=str(payload.get("email_code") or payload.get("code") or ""),
            invite_code=str(payload.get("invite_code") or ""),
            ip=self._registration_client_ip(),
            user_agent=self.headers.get("user-agent", ""),
            agreement_accepted=payload.get("agreement_accepted"),
            agreement_version=payload.get("agreement_version"),
        )
        self._json(result)

    def _auth_password_login(self) -> None:
        payload = self._read_json_body()
        result = login_password_user(
            AUTH_DB,
            account=str(payload.get("account") or ""),
            password=str(payload.get("password") or ""),
            ip=self._client_ip(),
        )
        self._json(result)

    def _auth_admin_login(self) -> None:
        payload = self._read_json_body()
        result = login_admin_password_user(
            AUTH_DB,
            account=str(payload.get("account") or ""),
            password=str(payload.get("password") or ""),
            ip=self._client_ip(),
        )
        self._json(result)

    def _auth_send_code(self) -> None:
        raise AuthError("短信验证码已关闭，请使用邮箱验证码注册。", 410)

    def _auth_send_email_code(self) -> None:
        payload = self._read_json_body()
        result = send_email_code(
            AUTH_DB,
            email=str(payload.get("email") or ""),
            purpose="register",
            ip=self._client_ip(),
            log_path=BASE_DIR / "work" / "email_codes.log",
        )
        self._json(result)

    def _auth_email_binding_code(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        result = send_email_binding_code(
            AUTH_DB,
            user_id=int(user["id"]),
            email=str(payload.get("email") or ""),
            ip=self._client_ip(),
            log_path=BASE_DIR / "work" / "email_codes.log",
        )
        self._json(result)

    def _auth_email_binding(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        updated = bind_user_email(
            AUTH_DB,
            user_id=int(user["id"]),
            email=str(payload.get("email") or ""),
            email_code=str(payload.get("email_code") or ""),
        )
        self._json({"user": updated})

    def _auth_logout(self) -> None:
        logout_user(AUTH_DB, self._bearer_token())
        self._json({"ok": True})

    def _auth_me(self) -> None:
        token = self._bearer_token()
        if token:
            user = require_user(AUTH_DB, token)
        else:
            user = get_current_user(AUTH_DB, token)
        self._json({"user": user})

    def _auth_email_preferences(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        if "update_emails_enabled" not in payload or type(payload["update_emails_enabled"]) is not bool:
            raise AuthError("update_emails_enabled 必须是布尔值", 400)
        updated = set_update_email_preference(
            AUTH_DB, user_id=int(user["id"]), enabled=payload["update_emails_enabled"]
        )
        self._json({"user": updated})

    def _pending_update_notices(self) -> None:
        user = self._require_user()
        self._json({"notices": list_pending_update_notices(AUTH_DB, user_id=int(user["id"]))})

    def _acknowledge_update_notice(self, path: str) -> None:
        user = self._require_user()
        parts = path.split("/")
        if len(parts) != 5 or parts[4] != "ack":
            self._json({"error": "not found"}, status=404)
            return
        ack = acknowledge_update_notice(AUTH_DB, notice_id=int(parts[3]), user_id=int(user["id"]))
        self._json({"acknowledgement": ack, "remaining": list_pending_update_notices(AUTH_DB, user_id=int(user["id"]))})

    def _submit_feedback(self) -> None:
        user = self._require_user()
        content_type = self.headers.get("content-type", "")
        attachment_path: Path | None = None
        if "multipart/form-data" in content_type:
            content_length = int(self.headers.get("content-length", "0") or 0)
            if content_length > FEEDBACK_IMAGE_MAX_BYTES + 256 * 1024:
                raise AuthError("截图不能超过 5MB", 413)
            filename, data, payload = self._read_multipart_form(content_type)
            attachment_name = ""
            attachment_mime = ""
            attachment_size = 0
            if data is not None:
                if len(data) > FEEDBACK_IMAGE_MAX_BYTES:
                    raise AuthError("截图不能超过 5MB", 413)
                extension, attachment_mime = _feedback_image_metadata(data)
                original_stem = Path(filename or "feedback").stem.strip()[:160] or "feedback"
                attachment_name = f"{original_stem}{extension}"
                FEEDBACK_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                attachment_path = FEEDBACK_UPLOAD_DIR / f"{uuid4().hex}{extension}"
                attachment_path.write_bytes(data)
                attachment_size = len(data)
            try:
                result = submit_feedback(
                    AUTH_DB,
                    user_id=int(user["id"]),
                    category=str(payload.get("category") or "建议"),
                    content=str(payload.get("content") or ""),
                    contact=str(payload.get("contact") or ""),
                    attachment_name=attachment_name,
                    attachment_path=str(attachment_path or ""),
                    attachment_mime=attachment_mime,
                    attachment_size=attachment_size,
                )
            except Exception:
                if attachment_path is not None:
                    attachment_path.unlink(missing_ok=True)
                raise
        else:
            payload = self._read_json_body()
            result = submit_feedback(
                AUTH_DB,
                user_id=int(user["id"]),
                category=str(payload.get("category") or "建议"),
                content=str(payload.get("content") or ""),
                contact=str(payload.get("contact") or ""),
            )
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"feedback": result, "user": refreshed})

    def _admin_feedback_attachment(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        attachment = get_feedback_attachment(AUTH_DB, feedback_id=int(parts[4]))
        if not attachment:
            self._json({"error": "反馈截图不存在"}, status=404)
            return
        file_path = Path(str(attachment["path"])).resolve()
        upload_root = FEEDBACK_UPLOAD_DIR.resolve()
        if upload_root not in file_path.parents or not file_path.is_file():
            self._json({"error": "反馈截图不存在"}, status=404)
            return
        self._serve_file(file_path)

    def _create_order(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        package_id = str(payload.get("package_id") or "")
        if not package_id and user.get("role") != "admin":
            raise AuthError("请选择有效的次数包", 400)
        result = create_order(
            AUTH_DB,
            user_id=int(user["id"]),
            package_id=package_id,
            plan_name=str(payload.get("plan_name") or "次数包"),
            credits=int(payload.get("credits") or 0),
            amount_cents=int(payload.get("amount_cents") or 0),
        )
        self._json({"order": result})

    def _get_order(self, path: str) -> None:
        user = self._require_user()
        parts = path.split("/")
        if len(parts) != 4:
            self._json({"error": "not found"}, status=404)
            return
        order = get_order(
            AUTH_DB,
            order_id=int(parts[3]),
            user_id=int(user["id"]),
            admin=user.get("role") == "admin",
        )
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"order": order, "user": refreshed})

    def _pay_packages(self) -> None:
        self._json({"packages": credit_packages()})

    def _public_membership_plans(self) -> None:
        self._json(public_membership_catalog())

    def _public_credit_catalog(self) -> None:
        self._json(public_credit_catalog())

    def _membership_plans(self) -> None:
        self._require_user()
        self._json(public_membership_catalog(include_payment_assets=True))

    def _latest_credit_order(self) -> None:
        user = self._require_user()
        order = latest_credit_order(AUTH_DB, user_id=int(user["id"]))
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"order": order, "user": refreshed, **public_credit_catalog(include_payment_assets=True)})

    def _latest_membership_order(self) -> None:
        user = self._require_user()
        # `order` is the checkout to resume (pending/submitted/rejected) or
        # null so a renewing member is offered a new order; `last_order` keeps
        # the most recent order of any status for display.
        order = latest_open_membership_order(AUTH_DB, user_id=int(user["id"]))
        last_order = latest_membership_order(AUTH_DB, user_id=int(user["id"]))
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json(
            {
                "order": order,
                "last_order": last_order,
                "user": refreshed,
                **public_membership_catalog(include_payment_assets=True),
            }
        )

    def _create_membership_order(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        order = create_membership_order(
            AUTH_DB,
            user_id=int(user["id"]),
            plan_id=str(payload.get("plan_id") or "monthly_membership"),
            client_request_id=str(payload.get("client_request_id") or ""),
        )
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"order": order, "user": refreshed, **public_membership_catalog(include_payment_assets=True)})

    def _create_credit_order(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        order = create_credit_order(
            AUTH_DB,
            user_id=int(user["id"]),
            credits=payload.get("credits"),
        )
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"order": order, "user": refreshed, **public_credit_catalog(include_payment_assets=True)})

    def _submit_credit_payment(self, path: str) -> None:
        user = self._require_user()
        parts = path.split("/")
        if len(parts) != 7 or parts[6] != "submit":
            self._json({"error": "not found"}, status=404)
            return
        payload = self._read_json_body()
        order = submit_credit_payment(
            AUTH_DB,
            order_id=int(parts[5]),
            user_id=int(user["id"]),
            payment_method=str(payload.get("payment_method") or ""),
            payer_name=str(payload.get("payer_name") or ""),
            payer_paid_at=str(payload.get("payer_paid_at") or ""),
            submitted_amount_cents=payload.get("submitted_amount_cents"),
            payer_note=str(payload.get("payer_note") or ""),
        )
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"order": order, "user": refreshed})

    def _submit_membership_payment(self, path: str) -> None:
        user = self._require_user()
        parts = path.split("/")
        if len(parts) != 7 or parts[6] not in {"submit", "cancel"} or not parts[5].isdigit() or len(parts[5]) > 12:
            self._json({"error": "not found"}, status=404)
            return
        if parts[6] == "cancel":
            order = cancel_membership_order(AUTH_DB, order_id=int(parts[5]), user_id=int(user["id"]))
            refreshed = get_current_user(AUTH_DB, self._bearer_token())
            self._json({"order": order, "user": refreshed})
            return
        payload = self._read_json_body()
        order = submit_membership_payment(
            AUTH_DB,
            order_id=int(parts[5]),
            user_id=int(user["id"]),
            payment_method=str(payload.get("payment_method") or ""),
            payer_name=str(payload.get("payer_name") or ""),
            payer_paid_at=str(payload.get("payer_paid_at") or ""),
            submitted_amount_cents=payload.get("submitted_amount_cents"),
            payer_note=str(payload.get("payer_note") or ""),
        )
        refreshed = get_current_user(AUTH_DB, self._bearer_token())
        self._json({"order": order, "user": refreshed})

    def _admin_manual_grant_membership(self) -> None:
        admin = self._require_admin()
        payload = self._read_json_body()
        raw_order_id = payload.get("order_id")
        result = manual_grant_membership(
            AUTH_DB,
            admin_id=int(admin["id"]),
            user_id=payload.get("user_id"),
            plan_id=str(payload.get("plan_id") or ""),
            payment_method=str(payload.get("payment_method") or ""),
            amount_cents=payload.get("amount_cents"),
            payer_name=str(payload.get("payer_name") or ""),
            payer_paid_at=str(payload.get("payer_paid_at") or ""),
            reason=str(payload.get("reason") or ""),
            request_id=str(payload.get("request_id") or ""),
            order_id=None if raw_order_id in (None, "", 0) else raw_order_id,
        )
        self._json(result)

    def _alipay_precreate(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        order_id = int(payload.get("order_id") or 0)
        order = get_order(AUTH_DB, order_id=order_id, user_id=int(user["id"]), admin=user.get("role") == "admin")
        if order["status"] == "paid":
            self._json({"order": order, "paid": True})
            return
        result = _alipay_trade_precreate(order)
        self._json({"order": order, **result})

    def _alipay_notify(self) -> None:
        try:
            payload = self._read_form_body()
            if not _alipay_verify_payload(payload):
                self._plain("failure")
                return
            trade_status = str(payload.get("trade_status") or "")
            if trade_status not in {"TRADE_SUCCESS", "TRADE_FINISHED"}:
                self._plain("success")
                return
            order = mark_order_paid_by_order_no(
                AUTH_DB,
                order_no=str(payload.get("out_trade_no") or ""),
                total_amount=str(payload.get("total_amount") or ""),
                provider_trade_no=str(payload.get("trade_no") or ""),
                payment_provider="alipay",
            )
            _write_api_event("alipay_notify", {"order_no": order.get("order_no"), "trade_no": payload.get("trade_no")})
            self._plain("success")
        except Exception as exc:
            _write_api_error(
                request_id=getattr(self, "_request_id", uuid4().hex),
                method=self.command,
                path=self._request_path(),
                run_id="",
                stage="alipay_notify",
                exc=exc,
                recovered=False,
            )
            self._plain("failure")

    def _jinshuju_checkout(self) -> None:
        user = self._require_user()
        payload = self._read_json_body()
        package_id = str(payload.get("package_id") or "")
        if not package_id:
            raise AuthError("请选择有效的次数包", 400)
        order = create_order(
            AUTH_DB,
            user_id=int(user["id"]),
            package_id=package_id,
        )
        checkout_url = _jinshuju_checkout_url(order=order, user=user, package_id=package_id)
        self._json({"order": order, "checkout_url": checkout_url, "provider": "jinshuju"})

    def _jinshuju_notify(self) -> None:
        try:
            _assert_webhook_secret(
                expected=os.getenv("JINSHUJU_WEBHOOK_SECRET", os.getenv("WEBHOOK_SECRET", "")),
                header_value=self.headers.get("x-jinshuju-secret", "") or self.headers.get("x-webhook-secret", ""),
                query=urlparse(self.path).query,
            )
            payload = self._read_webhook_payload()
            result = _process_jinshuju_payment_webhook(payload)
            _write_api_event(
                "jinshuju_notify",
                {
                    "order_no": result.get("order", {}).get("order_no"),
                    "provider_trade_no": result.get("provider_trade_no"),
                    "ignored": bool(result.get("ignored")),
                },
            )
            self._json({"ok": True, **result}, status=202)
        except AuthError as exc:
            _write_api_error(
                request_id=getattr(self, "_request_id", uuid4().hex),
                method=self.command,
                path=self._request_path(),
                run_id="",
                stage="jinshuju_notify",
                exc=exc,
                recovered=False,
            )
            status = exc.status if exc.status in {401, 403} else 202
            self._json({"ok": False, "error": exc.message}, status=status)
        except Exception as exc:
            _write_api_error(
                request_id=getattr(self, "_request_id", uuid4().hex),
                method=self.command,
                path=self._request_path(),
                run_id="",
                stage="jinshuju_notify",
                exc=exc,
                recovered=False,
            )
            self._json({"ok": False, "error": "金数据回调处理失败"}, status=500)

    def _create_stock_research_job(self) -> None:
        user = self._require_user()
        request_payload = self._read_json_body()
        requested_provider = str(request_payload.get("provider") or "") if user.get("role") == "admin" else ""
        job = create_stock_research_job(
            AUTH_DB,
            user=user,
            payload=request_payload,
            request_ip=self._client_ip(),
            provider_name=requested_provider,
        )
        quota = stock_research_quota_status(AUTH_DB, user_id=int(user["id"]))
        reused = bool(job.get("cache_hit"))
        charged = bool(job.get("charged"))
        credits_spent = int(job.get("credits_spent") or 0)
        self._json(
            {
                "job": job,
                "quota": quota,
                "billing_cost": credits_spent if reused else int(quota["next_credit_cost"]),
                "charged": charged,
                "billing_mode": str(job.get("billing_mode") or ""),
                "existing_access": bool(job.get("existing_access")),
                "reused": reused,
            },
            status=200 if reused else 202,
        )

    def _stock_research_job_status(self, path: str) -> None:
        user = self._require_user()
        job_id = path.split("/")[4]
        job = get_stock_research_job(AUTH_DB, job_id, user_id=int(user["id"]))
        self._json({"job": job}, cache_control="no-store")

    def _stock_research_reports(self) -> None:
        user = self._require_user()
        limit = self._query_int("limit", default=30)
        self._json({
            "reports": list_stock_research_reports(AUTH_DB, user_id=int(user["id"]), limit=limit),
            "quota": stock_research_quota_status(AUTH_DB, user_id=int(user["id"])),
        })

    def _stock_research_report(self, path: str) -> None:
        user = self._require_user()
        report_id = path.rsplit("/", 1)[-1]
        self._json({"report": get_stock_research_report(AUTH_DB, report_id, user_id=int(user["id"]))})

    def _admin_stock_research_jobs(self) -> None:
        self._require_admin()
        status = self._query_value("status")
        limit = self._query_int("limit", default=100)
        jobs = list_admin_stock_research_jobs(AUTH_DB, status=status, limit=limit)
        self._json({"jobs": jobs, "total": len(jobs)}, cache_control="no-store")

    def _admin_stock_research_benchmark(self) -> None:
        self._require_admin()
        self._json(stock_research_benchmark_summary(AUTH_DB), cache_control="no-store")

    def _admin_record_stock_research_benchmark(self) -> None:
        admin = self._require_admin()
        self._json(record_stock_research_benchmark_result(AUTH_DB, admin_id=int(admin["id"]), payload=self._read_json_body()))

    def _admin_stock_research_job_detail(self, path: str) -> None:
        self._require_admin()
        job_id = path.rsplit("/", 1)[-1]
        job = get_stock_research_job(AUTH_DB, job_id, admin=True)
        payload: dict[str, object] = {"job": job}
        if job.get("report_id"):
            payload["report"] = get_stock_research_report(AUTH_DB, str(job["report_id"]), admin=True)
        self._json(payload, cache_control="no-store")

    def _admin_retry_stock_research_job(self, path: str) -> None:
        self._require_admin()
        job_id = path.split("/")[-2]
        self._json({"job": retry_stock_research_job(AUTH_DB, job_id)}, status=202)

    def _admin_dashboard(self) -> None:
        self._require_admin()
        days = self._query_int("days", default=14)
        self._json(admin_dashboard(AUTH_DB, days=days))

    def _admin_users(self) -> None:
        self._require_admin()
        self._json(
            list_admin_users(
                AUTH_DB,
                query=self._query_value("q"),
                status=self._query_value("status") or "all",
                page=self._query_int("page", default=1),
                page_size=self._query_int("page_size", default=25),
            )
        )

    def _admin_orders(self) -> None:
        self._require_admin()
        self._json(
            list_admin_orders(
                AUTH_DB,
                query=self._query_value("q"),
                status=self._query_value("status") or "all",
                page=self._query_int("page", default=1),
                page_size=self._query_int("page_size", default=20),
            )
        )

    def _admin_feedback(self) -> None:
        self._require_admin()
        self._json(
            list_admin_feedback(
                AUTH_DB,
                query=self._query_value("q"),
                status=self._query_value("status") or "all",
                page=self._query_int("page", default=1),
                page_size=self._query_int("page_size", default=20),
            )
        )

    def _latest_update_notice(self) -> None:
        self._require_user()
        self._json({"notice": latest_published_update_notice(AUTH_DB)})

    def _admin_update_notices(self) -> None:
        self._require_admin()
        self._json(
            list_admin_update_notices(
                AUTH_DB,
                query=self._query_value("q"),
                status=self._query_value("status") or "all",
                page=self._query_int("page", default=1),
                page_size=self._query_int("page_size", default=12),
            )
        )

    def _admin_emails(self) -> None:
        self._require_admin()
        self._json(
            list_admin_email_campaigns(
                AUTH_DB,
                kind=self._query_value("kind") or "all",
                status=self._query_value("status") or "all",
                date_from=self._query_value("date_from"),
                date_to=self._query_value("date_to"),
                page=self._query_int("page", default=1),
                page_size=self._query_int("page_size", default=20),
            )
        )

    def _admin_email_provider_status(self) -> None:
        self._require_admin()
        self._json(provider_status(AUTH_DB, worker_count=_configured_update_email_worker_count()), cache_control="no-store")

    def _admin_outlook_connect(self) -> None:
        admin = self._require_admin()
        try:
            payload = begin_outlook_connection(AUTH_DB, admin_user_id=int(admin["id"]))
        except OutlookGraphError as exc:
            raise AuthError(str(exc), 400) from exc
        self._json(payload, status=201)

    def _admin_outlook_callback(self) -> None:
        public_site = os.getenv("PUBLIC_SITE_URL", "").strip().rstrip("/")
        destination = f"{public_site}/admin/emails" if public_site else "/admin/emails"
        provider_error = self._query_value("error")
        if provider_error:
            self._redirect(f"{destination}?outlook=cancelled")
            return
        try:
            redirect_path = complete_outlook_connection(
                AUTH_DB,
                state=self._query_value("state"),
                code=self._query_value("code"),
            )
            set_active_provider(AUTH_DB, "outlook_graph")
        except OutlookGraphError:
            self._redirect(f"{destination}?outlook=error")
            return
        safe_path = redirect_path if redirect_path == "/admin/emails" else "/admin/emails"
        destination = f"{public_site}{safe_path}" if public_site else safe_path
        self._redirect(f"{destination}?outlook=connected")

    def _admin_outlook_disconnect(self) -> None:
        self._require_admin()
        try:
            payload = disconnect_outlook(AUTH_DB)
        except OutlookGraphError as exc:
            raise AuthError(str(exc), 400) from exc
        self._json(payload)

    def _admin_outlook_poll(self) -> None:
        admin = self._require_admin()
        try:
            payload = poll_outlook_device_connection(AUTH_DB, admin_user_id=int(admin["id"]))
            if payload.get("connected"):
                set_active_provider(AUTH_DB, "outlook_graph")
                payload["provider"] = "outlook_graph"
        except OutlookGraphError as exc:
            raise AuthError(str(exc), 400) from exc
        self._json(payload)

    def _admin_email_provider_select(self) -> None:
        self._require_admin()
        payload = self._read_json_body()
        try:
            status_payload = set_active_provider(AUTH_DB, str(payload.get("provider") or ""))
        except OutlookGraphError as exc:
            raise AuthError(str(exc), 400) from exc
        self._json(status_payload)

    def _admin_email_provider_test(self) -> None:
        self._require_admin()
        payload = self._read_json_body()
        self._json(send_email_provider_test(str(payload.get("email") or "")))

    def _admin_email_detail(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        self._json(
            get_admin_email_campaign_detail(
                AUTH_DB,
                kind=parts[4],
                campaign_id=int(parts[5]),
            )
        )

    def _admin_email_deliveries(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        self._json(
            list_admin_email_deliveries(
                AUTH_DB,
                kind=parts[4],
                campaign_id=int(parts[5]),
                status=self._query_value("status") or "all",
                query=self._query_value("q"),
                page=self._query_int("page", default=1),
                page_size=self._query_int("page_size", default=20),
            )
        )

    def _admin_update_notice_action(self, path: str) -> None:
        admin = self._require_admin()
        parts = path.split("/")
        if len(parts) == 4:
            payload = self._read_json_body()
            items = _notice_items_from_payload(payload)
            status = str(payload.get("status") or "draft")
            if status == "published":
                send_email, request_id = _publish_email_options(payload)
            notice = create_update_notice(
                AUTH_DB,
                title=str(payload.get("title") or ""),
                version=str(payload.get("version") or ""),
                items=items,
                admin_id=int(admin["id"]),
                summary=str(payload.get("summary") or ""),
                content_markdown=str(payload.get("content_markdown") or ""),
                audience=str(payload.get("audience") or "registered_users"),
                expires_at=str(payload.get("expires_at") or ""),
                status="draft" if status == "published" else status,
            )
            if status == "published":
                result = publish_update_notice(
                    AUTH_DB,
                    notice_id=int(notice["id"]),
                    send_email=send_email,
                    request_id=request_id,
                    admin_id=int(admin["id"]),
                )
                if send_email:
                    UPDATE_EMAIL_QUEUE_WAKE.set()
                self._json(result, status=201)
            else:
                self._json({"notice": notice, "email_campaign": None}, status=201)
            return
        if len(parts) not in {5, 6}:
            self._json({"error": "not found"}, status=404)
            return
        notice_id = int(parts[4])
        if len(parts) == 5:
            payload = self._read_json_body()
            notice = update_update_notice(
                AUTH_DB,
                notice_id=notice_id,
                title=str(payload.get("title") or ""),
                version=str(payload.get("version") or ""),
                items=_notice_items_from_payload(payload),
                summary=str(payload.get("summary") or ""),
                content_markdown=str(payload.get("content_markdown") or ""),
                audience=str(payload.get("audience") or "registered_users"),
                expires_at=str(payload.get("expires_at") or ""),
            )
        elif parts[5] == "publish":
            payload = self._read_json_body()
            send_email, request_id = _publish_email_options(payload)
            result = publish_update_notice(
                AUTH_DB,
                notice_id=notice_id,
                send_email=send_email,
                request_id=request_id,
                admin_id=int(admin["id"]),
            )
            if send_email:
                UPDATE_EMAIL_QUEUE_WAKE.set()
            self._json(result)
            return
        elif parts[5] == "unpublish":
            notice = unpublish_update_notice(AUTH_DB, notice_id=notice_id)
        else:
            self._json({"error": "not found"}, status=404)
            return
        self._json({"notice": notice})

    def _admin_retry_update_email_campaign(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        if len(parts) != 6 or parts[5] != "retry":
            self._json({"error": "not found"}, status=404)
            return
        campaign = retry_update_email_campaign(AUTH_DB, campaign_id=int(parts[4]))
        UPDATE_EMAIL_QUEUE_WAKE.set()
        self._json({"email_campaign": campaign})

    def _admin_retry_daily_top5_email_campaign(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        if len(parts) != 6 or parts[5] != "retry":
            self._json({"error": "not found"}, status=404)
            return
        campaign = retry_daily_top5_email_campaign(AUTH_DB, campaign_id=int(parts[4]))
        UPDATE_EMAIL_QUEUE_WAKE.set()
        self._json({"email_campaign": campaign})

    def _admin_retry_daily_top5_close_email_campaign(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        if len(parts) != 6 or parts[5] != "retry":
            self._json({"error": "not found"}, status=404)
            return
        campaign = retry_daily_top5_close_email_campaign(AUTH_DB, campaign_id=int(parts[4]))
        UPDATE_EMAIL_QUEUE_WAKE.set()
        self._json({"email_campaign": campaign})

    def _admin_retry_ai_report_email_campaign(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        if len(parts) != 6 or parts[5] != "retry":
            self._json({"error": "not found"}, status=404)
            return
        campaign = retry_ai_report_email_campaign(AUTH_DB, campaign_id=int(parts[4]))
        UPDATE_EMAIL_QUEUE_WAKE.set()
        self._json({"email_campaign": campaign})

    def _admin_review_feedback(self, path: str) -> None:
        self._require_admin()
        parts = path.split("/")
        if len(parts) != 5:
            self._json({"error": "not found"}, status=404)
            return
        payload = self._read_json_body()
        result = review_feedback(
            AUTH_DB,
            feedback_id=int(parts[4]),
            status=str(payload.get("status") or ""),
            admin_note=str(payload.get("admin_note") or ""),
        )
        self._json({"feedback": result})

    def _admin_order_action(self, path: str) -> None:
        admin = self._require_admin()
        parts = path.split("/")
        if len(parts) != 6:
            self._json({"error": "not found"}, status=404)
            return
        if parts[5] == "paid":
            result = mark_order_paid(AUTH_DB, order_id=int(parts[4]))
        elif parts[5] == "confirm-membership":
            payload = self._read_json_body()
            result = confirm_membership_order(
                AUTH_DB,
                order_id=int(parts[4]),
                admin_id=int(admin["id"]),
                admin_note=str(payload.get("admin_note") or ""),
            )
        elif parts[5] == "confirm-credits":
            payload = self._read_json_body()
            result = confirm_credit_order(
                AUTH_DB,
                order_id=int(parts[4]),
                admin_id=int(admin["id"]),
                admin_note=str(payload.get("admin_note") or ""),
            )
        elif parts[5] in {"reject", "reject-membership"}:
            payload = self._read_json_body()
            result = reject_membership_order(
                AUTH_DB,
                order_id=int(parts[4]),
                admin_id=int(admin["id"]),
                admin_note=str(payload.get("admin_note") or ""),
            )
        elif parts[5] == "reject-credits":
            payload = self._read_json_body()
            result = reject_credit_order(
                AUTH_DB,
                order_id=int(parts[4]),
                admin_id=int(admin["id"]),
                admin_note=str(payload.get("admin_note") or ""),
            )
        else:
            self._json({"error": "not found"}, status=404)
            return
        self._json({"order": result})

    def _admin_user_action(self, path: str) -> None:
        admin = self._require_admin()
        parts = path.split("/")
        if len(parts) != 6:
            self._json({"error": "not found"}, status=404)
            return
        payload = self._read_json_body()
        user_id = int(parts[4])
        if parts[5] == "credits":
            result = adjust_user_credits(
                AUTH_DB,
                user_id=user_id,
                delta=payload.get("credits"),
                reason=str(payload.get("reason") or ""),
                request_id=str(payload.get("request_id") or ""),
                admin_id=int(admin["id"]),
            )
            self._json(result)
            return
        if parts[5] == "status":
            expected_identity = str(payload.get("expected_identity") or "").strip()
            if not expected_identity:
                raise AuthError("必须明确目标用户名，请刷新列表后重试", 400)
            result = set_user_status(
                AUTH_DB,
                user_id=user_id,
                status=str(payload.get("status") or ""),
                admin_id=int(admin["id"]),
                expected_identity=expected_identity,
            )
            self._json(result)
            return
        self._json({"error": "not found"}, status=404)

    def _admin_grant_all_user_credits(self) -> None:
        admin = self._require_admin()
        payload = self._read_json_body()
        result = grant_credits_to_all_users(
            AUTH_DB,
            credits=payload.get("credits"),
            reason=str(payload.get("reason") or ""),
            request_id=str(payload.get("request_id") or ""),
            admin_id=int(admin["id"]),
        )
        self._json(result)

    def _create_reports_resilient(self) -> None:
        run_id = ""
        run_dir: Path | None = None
        try:
            self._set_stage("parse_multipart")
            content_type = self.headers.get("content-type", "")
            if "multipart/form-data" not in content_type:
                self._json({"error": "expected multipart/form-data"}, status=400)
                return

            filename, data, fields = self._read_multipart_form(content_type)
            manual_trade = _manual_trade_from_fields(fields)
            if filename or data is not None:
                self._json(
                    {
                        "error": "AI 复盘文件上传暂不可用，请改用手动输入。",
                        "code": "AI_REVIEW_FILE_UPLOAD_DISABLED",
                    },
                    status=410,
                )
                return
            if not manual_trade:
                self._json({"error": "请填写手动交易信息"}, status=400)
                return
            research_model_tier = normalize_research_model_tier(fields.get("research_model_tier") or fields.get("better_report"))

            upload_path: Path | None = None

            self._set_stage("create_run")
            run_id = uuid4().hex
            run_dir = REPORT_DIR / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            if manual_trade:
                self._set_stage("write_manual_trade", run_id=run_id)
                (run_dir / "manual_trade_source.json").write_text(
                    json.dumps(manual_trade, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

            self._set_stage("queued", run_id=run_id)
            status_payload = _report_status_payload(run_id, status="queued", stage="queued", request_id=self._request_id)
            status_payload["user_id"] = getattr(self, "_report_user_id", 0)
            status_payload["billing_status"] = "pending_generation"
            _write_report_status_payload(run_dir, status_payload)
            _start_report_generation_task(
                run_id=run_id,
                run_dir=run_dir,
                upload_path=upload_path,
                manual_trade=manual_trade,
                research_model_tier=research_model_tier,
                request_id=self._request_id,
            )
            queued = _report_status_payload(run_id, status="queued", stage="queued")
            queued["billing_status"] = "pending_generation"
            pending_user = getattr(self, "_pending_user", None)
            if pending_user:
                queued["user"] = pending_user
            self._json(queued, status=202)
        except Exception as exc:
            recovered = _recover_report_manifest(run_id, run_dir) if run_id and run_dir else None
            if recovered:
                _write_api_error(
                    request_id=self._request_id,
                    method=self.command,
                    path=self._request_path(),
                    run_id=run_id,
                    stage=self._stage,
                    exc=exc,
                    recovered=True,
                )
                recovered["warning"] = "report generation recovered from completed artifacts"
                recovered["error"] = "Recovered after report generation error"
                recovered["detail"] = str(exc)
                recovered["request_id"] = self._request_id
                recovered["stage"] = self._stage
                recovered["run_id"] = run_id
                self._json(recovered)
                return
            raise

    def _create_watch_plan(self) -> None:
        user = self._require_user()
        updated_user = consume_feature_credit(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="watch_plan",
            ip=self._client_ip(),
        )
        self._set_stage("create_watch_plan")
        payload = self._read_json_body()
        stock_name = str(payload.get("stock_name") or "").strip()
        buy_date = str(payload.get("buy_date") or "").strip()
        position = str(payload.get("position") or "").strip()
        buy_price = _optional_float(payload.get("buy_price"))
        if not stock_name:
            raise ValueError("请填写股票名称")
        if not buy_date:
            raise ValueError("请填写买入时间")
        if not position:
            raise ValueError("请填写仓位")
        if buy_price is None:
            raise ValueError("请填写买入价")

        self._set_stage("watch_plan_agent")
        plan = build_watch_plan(
            stock_name=stock_name,
            buy_date=buy_date,
            position=position,
            buy_price=buy_price,
            cache_db=CACHE_DB,
        )
        plan.user_id = int(user["id"])
        self._set_stage("save_watch_plan")
        plans = [item for item in load_plans(ALERT_PLANS) if item.plan_id != plan.plan_id]
        plans.insert(0, plan)
        save_plans(ALERT_PLANS, plans)
        user_plans = _watch_plans_for_user(plans, user_id=int(user["id"]))
        self._json({"plan": _plan_payload(plan), "plans": [_plan_payload(item) for item in user_plans], "user": updated_user})

    def _clear_watch_plans(self) -> None:
        user = self._require_user()
        plans = load_plans(ALERT_PLANS)
        user_plan_ids = {
            plan.plan_id for plan in _watch_plans_for_user(plans, user_id=int(user["id"]))
        }
        remaining_plans = [plan for plan in plans if plan.plan_id not in user_plan_ids]
        save_plans(ALERT_PLANS, remaining_plans)
        seen_map = _load_seen_event_map(WATCH_SEEN_EVENTS)
        remaining_seen = {
            key: value
            for key, value in seen_map.items()
            if key.split(":", 1)[0] not in user_plan_ids
        }
        _save_seen_event_map(WATCH_SEEN_EVENTS, remaining_seen)
        self._json({"plans": []})

    def _poll_watch_plans(self) -> None:
        user = self._require_user()
        _ = self._read_json_body()
        all_plans = load_plans(ALERT_PLANS)
        plans = _watch_plans_for_user(all_plans, user_id=int(user["id"]))
        quotes, candidate_events, errors = evaluate_plans(plans)
        seen_map = _load_seen_event_map(WATCH_SEEN_EVENTS)
        voice_settings = load_voice_settings(VOICE_SETTINGS_PATH)
        fresh_events: list[dict] = []
        plans_changed = False

        for event in candidate_events:
            key = event_dedupe_key(event)
            if key in seen_map:
                continue

            payload = _event_payload(event, voice_settings, errors)
            fresh_events.append(payload)
            seen_map[key] = payload["occurred_at"]

            response_id = payload.get("agent_response_id", "")
            if response_id and event.plan.agent_response_id != response_id:
                event.plan.agent_response_id = response_id
                plans_changed = True

        if plans_changed:
            changed_by_id = {plan.plan_id: plan for plan in plans}
            save_plans(ALERT_PLANS, [changed_by_id.get(plan.plan_id, plan) for plan in all_plans])
        _save_seen_event_map(WATCH_SEEN_EVENTS, seen_map)

        self._json(
            {
                "plans": [_plan_payload(plan) for plan in plans],
                "quotes": [asdict(quote) for quote in quotes],
                "events": fresh_events,
                "errors": errors,
            }
        )

    def _extract_watch_form_ocr(self) -> None:
        content_type = self.headers.get("content-type", "")
        if "multipart/form-data" not in content_type:
            self._json({"error": "expected multipart/form-data"}, status=400)
            return

        filename, data = self._read_multipart_file(content_type)
        if not filename or data is None:
            self._json({"error": "missing file"}, status=400)
            return

        filename = Path(filename or "watch-ocr.jpg").name
        suffix = Path(filename).suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp"}:
            self._json({"error": "OCR 仅支持 png/jpg/jpeg/webp 图片"}, status=400)
            return

        run_id = uuid4().hex
        upload_path = UPLOAD_DIR / f"watch_ocr_{run_id}{suffix}"
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        upload_path.write_bytes(data)

        fields = extract_watch_form_from_image(upload_path)
        self._json({"fields": fields})

    def _save_watch_voice_settings(self) -> None:
        payload = self._read_json_body()
        settings = normalize_voice_settings(payload)
        saved = save_voice_settings(VOICE_SETTINGS_PATH, settings)
        self._json(voice_settings_payload(saved))

    def _preview_watch_voice(self) -> None:
        payload = self._read_json_body()
        settings = normalize_voice_settings(payload)
        preview = preview_voice_line(settings.preview_text, WATCH_AUDIO_DIR, settings)
        result = {
            "voice_line": str(preview.get("voice_line") or settings.preview_text),
            "provider": str(preview.get("provider") or settings.provider),
            "voice": str(
                preview.get("voice")
                or (settings.openai_voice if settings.provider == "openai" else settings.edge_voice)
            ),
        }
        audio_url = _audio_url(preview.get("audio_path"))
        if audio_url:
            result["audio_url"] = audio_url
        self._json(result)

    def _read_json_body(self) -> dict:
        content_length = int(self.headers.get("content-length", "0") or 0)
        if content_length <= 0:
            return {}
        raw = self.rfile.read(content_length)
        if not raw.strip():
            return {}
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
        return payload

    def _read_form_body(self) -> dict[str, str]:
        content_length = int(self.headers.get("content-length", "0") or 0)
        if content_length <= 0:
            return {}
        raw = self.rfile.read(content_length)
        parsed = parse_qs(raw.decode("utf-8", errors="ignore"), keep_blank_values=True)
        return {key: values[-1] if values else "" for key, values in parsed.items()}

    def _read_webhook_payload(self) -> object:
        content_length = int(self.headers.get("content-length", "0") or 0)
        if content_length <= 0:
            return {}
        raw = self.rfile.read(content_length)
        if not raw.strip():
            return {}
        content_type = self.headers.get("content-type", "")
        text = raw.decode("utf-8", errors="replace")
        if "application/json" in content_type or text.strip().startswith(("{", "[")):
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError("invalid webhook JSON body") from exc
        return {"raw_text": text}

    def _read_multipart_file(self, content_type: str) -> tuple[str, bytes | None]:
        filename, data, _ = self._read_multipart_form(content_type)
        return filename, data

    def _read_multipart_form(self, content_type: str) -> tuple[str, bytes | None, dict[str, str]]:
        match = re.search(r"boundary=(?P<boundary>[^;]+)", content_type)
        if not match:
            return "", None, {}
        boundary = match.group("boundary").strip().strip('"').encode("utf-8")
        content_length = int(self.headers.get("content-length", "0") or 0)
        body = self.rfile.read(content_length)
        marker = b"--" + boundary
        filename = ""
        file_content: bytes | None = None
        fields: dict[str, str] = {}
        for raw_part in body.split(marker):
            if b"\r\n\r\n" not in raw_part:
                continue
            header_bytes, content = raw_part.split(b"\r\n\r\n", 1)
            header_text = header_bytes.decode("utf-8", errors="ignore")
            if content.endswith(b"\r\n"):
                content = content[:-2]
            name_match = re.search(r'name="(?P<name>[^"]*)"', header_text)
            field_name = name_match.group("name") if name_match else ""
            if field_name == "file" and b"filename=" in header_bytes:
                filename_match = re.search(r'filename="(?P<filename>[^"]*)"', header_text)
                filename = filename_match.group("filename") if filename_match else "upload.csv"
                file_content = content
            elif field_name:
                fields[field_name] = content.decode("utf-8", errors="ignore").strip()
        return filename, file_content, fields

    def _serve_report(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 5:
            self._json({"error": "not found"}, status=404)
            return
        run_id = parts[3]
        filename = Path(unquote(parts[4])).name
        run_dir = REPORT_DIR / run_id
        user = self._require_user()
        if not _user_can_access_review_report(run_dir, user):
            self._json({"error": "report not found"}, status=404)
            return
        if filename == "status":
            self._serve_report_status(run_id, run_dir)
            return
        report_path = _resolve_report_file(run_id, run_dir, filename)
        if not report_path.exists() or not report_path.is_file():
            self._json({"error": "report not found"}, status=404)
            return
        if _is_presenter_report_file(report_path):
            _normalize_presenter_score_file(report_path)
        self._serve_file(report_path)

    def _serve_report_status(self, run_id: str, run_dir: Path) -> None:
        existing_status = _read_report_status_payload(run_dir) or {}
        recovered = _recover_report_manifest(run_id, run_dir)
        if recovered:
            recovered["status"] = "done"
            recovered["stage"] = "done"
            recovered["status_url"] = f"/api/reports/{run_id}/status"
            _copy_report_billing_fields(existing_status, recovered)
            self._json(recovered)
            return
        status_path = run_dir / REPORT_STATUS_NAME
        if not status_path.exists():
            self._json(_report_status_payload(run_id, status="queued", stage="queued"))
            return
        try:
            payload = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._json(_api_error_payload(exc, request_id=getattr(self, "_request_id", ""), run_id=run_id, stage="read_status"), status=500)
            return
        self._json(payload)

    def _serve_market_day_report(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 6:
            self._json({"error": "not found"}, status=404)
            return
        run_id = parts[4]
        filename = Path(unquote(parts[5])).name
        run_dir = MARKET_DAY_REPORT_DIR / run_id
        user = self._require_user()
        if not run_dir.exists() or not run_dir.is_dir():
            self._json({"error": "market day report not found"}, status=404)
            return
        report_path = run_dir / MARKET_DAY_REPORT_NAME
        report = _read_json_file(report_path) if report_path.exists() else {}
        free_history = bool(report) and _is_free_history_date(_market_day_report_date(report))
        access = free_history or has_feature_access(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="market_day_report",
            related_id=run_id,
        )
        if filename == "status":
            self._serve_market_day_status(run_id, run_dir, user=user, access=access)
            return
        if not access:
            self._json({"error": "report access requires view confirmation"}, status=402)
            return
        report_path = run_dir / filename
        if filename != MARKET_DAY_REPORT_NAME or not report_path.exists() or not report_path.is_file():
            self._json({"error": "market day report not found"}, status=404)
            return
        self._serve_file(report_path)

    def _serve_market_day_status(self, run_id: str, run_dir: Path, *, user: dict, access: bool) -> None:
        report_path = run_dir / MARKET_DAY_REPORT_NAME
        status_path = run_dir / REPORT_STATUS_NAME
        if report_path.exists():
            if not access:
                self._json({"error": "report access requires view confirmation"}, status=402)
                return
            payload = _read_market_day_status_payload(run_dir) or _market_day_status_payload(run_id, status="done", stage="done")
            payload.update(
                {
                    "run_id": run_id,
                    "status": "done",
                    "stage": "done",
                    "status_url": f"/api/market-day/reports/{run_id}/status",
                    "report_url": f"/api/market-day/reports/{run_id}/{MARKET_DAY_REPORT_NAME}",
                }
            )
            payload["report"] = _read_json_file(report_path)
            self._json(payload)
            return
        if not status_path.exists():
            self._json(_market_day_status_payload(run_id, status="queued", stage="queued"))
            return
        try:
            payload = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._json(_api_error_payload(exc, request_id=getattr(self, "_request_id", ""), run_id=run_id, stage="read_market_day_status"), status=500)
            return
        owner_id = int(payload.get("user_id") or 0)
        if not access and owner_id != int(user["id"]):
            self._json({"error": "report access denied"}, status=403)
            return
        if not access:
            payload.pop("report", None)
            payload.pop("user", None)
        self._json(payload)

    def _serve_ai_research_report(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 6:
            self._json({"error": "not found"}, status=404)
            return
        user = self._require_user()
        run_id = parts[4]
        filename = Path(unquote(parts[5])).name
        run_dir = AI_RESEARCH_REPORT_DIR / run_id
        if not run_dir.exists() or not run_dir.is_dir():
            self._json({"error": "AI research report not found"}, status=404)
            return
        report_path = run_dir / AI_RESEARCH_REPORT_NAME
        report = _read_json_file(report_path) if report_path.exists() else {}
        access = (bool(report) and _is_free_history_date(_ai_research_report_date(report))) or has_feature_access(
            AUTH_DB,
            user_id=int(user["id"]),
            feature="ai_research_view",
            related_id=run_id,
        )
        if filename == "status":
            self._serve_ai_research_status(run_id, run_dir, access=access)
            return
        if not access:
            self._json({"error": "report access requires view confirmation"}, status=402)
            return
        report_path = run_dir / filename
        if filename != AI_RESEARCH_REPORT_NAME or not report_path.exists() or not report_path.is_file():
            self._json({"error": "AI research report not found"}, status=404)
            return
        self._serve_file(report_path)

    def _serve_ai_research_status(self, run_id: str, run_dir: Path, *, access: bool) -> None:
        if not access:
            self._json({"error": "请点击查看并确认扣除 2 次使用机会"}, status=402)
            return
        report_path = run_dir / AI_RESEARCH_REPORT_NAME
        status_path = run_dir / REPORT_STATUS_NAME
        if report_path.exists():
            payload = _read_ai_research_status_payload(run_dir) or _ai_research_status_payload(run_id, status="done", stage="done")
            payload.update(
                {
                    "run_id": run_id,
                    "status": "done",
                    "stage": "done",
                    "status_url": f"/api/ai-research/reports/{run_id}/status",
                    "report_url": f"/api/ai-research/reports/{run_id}/{AI_RESEARCH_REPORT_NAME}",
                }
            )
            payload["report"] = _read_json_file(report_path)
            self._json(payload)
            return
        if not status_path.exists():
            self._json(_ai_research_status_payload(run_id, status="queued", stage="queued"))
            return
        try:
            payload = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception as exc:
            self._json(_api_error_payload(exc, request_id=getattr(self, "_request_id", ""), run_id=run_id, stage="read_ai_research_status"), status=500)
            return
        self._json(payload)

    def _serve_watch_audio(self, path: str) -> None:
        parts = path.split("/")
        if len(parts) != 5:
            self._json({"error": "not found"}, status=404)
            return
        filename = Path(unquote(parts[4])).name
        audio_path = WATCH_AUDIO_DIR / filename
        if not audio_path.exists() or not audio_path.is_file():
            self._json({"error": "audio not found"}, status=404)
            return
        self._serve_file(audio_path)

    def _serve_file(self, file_path: Path) -> None:
        content_type = _content_type_with_charset(file_path.name)
        data = file_path.read_bytes()
        self.send_response(200)
        self._cors_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _request_path(self) -> str:
        return urlparse(self.path).path

    def _query_value(self, key: str) -> str:
        values = parse_qs(urlparse(self.path).query, keep_blank_values=True).get(key, [])
        return values[-1].strip() if values else ""

    def _query_int(self, key: str, *, default: int) -> int:
        value = self._query_value(key)
        if not value:
            return default
        try:
            return int(value)
        except ValueError:
            return default

    def _json(self, payload: dict, status: int = 200, *, cache_control: str = "") -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def _plain(self, text: str, status: int = 200) -> None:
        data = text.encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def _redirect(self, location: str, status: int = 302) -> None:
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Webhook-Secret, X-Jinshuju-Secret, X-Auction-Strength-Secret, X-Market-Day-Secret")

    def _begin_request(self) -> None:
        self._request_id = uuid4().hex
        self._run_id = ""
        self._stage = "route"

    def _set_stage(self, stage: str, *, run_id: str | None = None) -> None:
        self._stage = stage
        if run_id is not None:
            self._run_id = run_id

    def _bearer_token(self) -> str:
        value = self.headers.get("authorization", "").strip()
        if value.lower().startswith("bearer "):
            return value[7:].strip()
        return ""

    def _require_user(self) -> dict:
        return require_user(AUTH_DB, self._bearer_token())

    def _require_admin(self) -> dict:
        return require_admin(AUTH_DB, self._bearer_token())

    def _client_ip(self) -> str:
        forwarded = self.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        if forwarded:
            return forwarded
        return self.client_address[0] if self.client_address else ""

    def _registration_client_ip(self) -> str:
        fallback = self.client_address[0] if self.client_address else ""
        return _audited_client_ip(self.headers.get("x-forwarded-for", ""), fallback)

    def _send_error(self, exc: Exception, status: int = 500) -> None:
        request_id = getattr(self, "_request_id", uuid4().hex)
        run_id = getattr(self, "_run_id", "")
        stage = getattr(self, "_stage", "unknown")
        response_status = _api_error_status(exc, status)
        _write_api_error(
            request_id=request_id,
            method=self.command,
            path=self._request_path(),
            run_id=run_id,
            stage=stage,
            exc=exc,
            recovered=False,
        )
        self._json(
            _api_error_payload(exc, request_id=request_id, run_id=run_id, stage=stage),
            status=response_status,
        )


def _plan_payload(plan: AlertPlan) -> dict:
    return asdict(plan)


def _feedback_image_metadata(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif", "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    raise AuthError("截图格式不支持，请上传 JPG、PNG、WebP 或 GIF 图片", 400)


def _content_type_with_charset(filename: str) -> str:
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if content_type in {"text/html", "text/plain", "text/csv", "application/json", "application/javascript"}:
        return f"{content_type}; charset=utf-8"
    return content_type



def _manual_trade_from_fields(fields: dict[str, str]) -> dict | None:
    enabled = str(fields.get("manual_trade") or "").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        return None

    stock_name = str(fields.get("manual_stock_name") or "").strip()
    stock_code = "".join(ch for ch in str(fields.get("manual_stock_code") or "") if ch.isdigit())
    trade_at = str(fields.get("manual_trade_at") or "").strip()
    side = _manual_side(fields.get("manual_side"))
    position = str(fields.get("manual_position") or "").strip()
    price = _optional_float(fields.get("manual_price"))

    if not stock_name:
        raise ValueError("请填写股票名字")
    if not stock_code:
        stock_code = resolve_stock_code(stock_name, allow_fetch=False)
    if not trade_at:
        raise ValueError("请选择交易时间")

    if price is None:
        raise ValueError("请填写买入价格")

    trade_date, trade_time = _manual_trade_datetime(trade_at)
    stock_code = stock_code.zfill(6)[-6:] if stock_code else ""
    return {
        "trade_date": trade_date,
        "trade_time": trade_time,
        "code": stock_code,
        "name": stock_name,
        "side": side,
        "price": price,
        "fee": 0.0,
        "market": "A-share",
        "source_text": f"manual input; name={stock_name}; code={stock_code or 'not resolved'}; price={price}",
        "position": position,
    }


def _manual_side(value: object) -> str:
    text = str(value or "").strip().lower()
    if text in {"sell", "s"} or "卖" in text:
        return "sell"
    return "buy"


def _manual_trade_datetime(value: str) -> tuple[str, str]:
    normalized = value.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            parsed = datetime.strptime(normalized, fmt)
            return parsed.strftime("%Y-%m-%d"), parsed.strftime("%H:%M:%S")
        except ValueError:
            continue
    raise ValueError("交易时间格式不正确")


def _manual_position_quantity(position: str) -> float:
    match = re.search(r"\d+(?:\.\d+)?", position.replace(",", ""))
    if not match:
        return 1.0
    value = float(match.group(0))
    return value if value > 0 else 1.0


def _write_manual_trade_csv(manual_trade: dict, output_csv: Path) -> Path:
    columns = [
        "trade_date",
        "trade_time",
        "code",
        "name",
        "side",
        "price",
        "fee",
        "market",
        "source_text",
    ]
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerow({column: manual_trade.get(column, "") for column in columns})
    return output_csv


def _start_report_generation_task(
    *,
    run_id: str,
    run_dir: Path,
    upload_path: Path | None,
    manual_trade: dict | None,
    research_model_tier: str,
    request_id: str,
) -> None:
    thread = threading.Thread(
        target=_run_report_generation_task,
        kwargs={
            "run_id": run_id,
            "run_dir": run_dir,
            "upload_path": upload_path,
            "manual_trade": manual_trade,
            "research_model_tier": research_model_tier,
            "request_id": request_id,
        },
        daemon=True,
        name=f"report-{run_id[:8]}",
    )
    thread.start()


def _run_report_generation_task(
    *,
    run_id: str,
    run_dir: Path,
    upload_path: Path | None,
    manual_trade: dict | None,
    research_model_tier: str,
    request_id: str,
) -> None:
    stage = "queued"
    try:
        stage = "manual_trade_file" if manual_trade else "ocr_trade_file"
        _write_report_status(run_id, run_dir, status="running", stage=stage, request_id=request_id)
        trades_path = run_dir / "ai_trades.csv"
        if manual_trade:
            _write_manual_trade_csv(manual_trade, trades_path)
        else:
            if upload_path is None:
                raise ValueError("missing upload file")
            trade_file_to_trade_csv(upload_path, trades_path)

        stage = "build_ai_review"
        _write_report_status(run_id, run_dir, status="running", stage=stage, request_id=request_id)
        results = run_simple_wang_review(
            trades_path=trades_path,
            output_dir=run_dir,
            requested_research_model_tier=research_model_tier,
        )

        stage = "write_aliases"
        _write_report_status(run_id, run_dir, status="running", stage=stage, request_id=request_id)
        _ensure_report_aliases(run_dir)

        stage = "write_manifest"
        _write_report_status(run_id, run_dir, status="running", stage=stage, request_id=request_id)
        manifest = _report_manifest(run_id, results)
        (run_dir / REPORT_MANIFEST_NAME).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        done = dict(manifest)
        done["status"] = "done"
        done["stage"] = "done"
        done["status_url"] = f"/api/reports/{run_id}/status"
        _copy_report_billing_fields(_read_report_status_payload(run_dir) or {}, done)
        _write_report_status_payload(run_dir, done)
    except Exception as exc:
        recovered = _recover_report_manifest(run_id, run_dir)
        if recovered:
            recovered["status"] = "done"
            recovered["stage"] = "done"
            recovered["status_url"] = f"/api/reports/{run_id}/status"
            recovered["warning"] = "report generation recovered from completed artifacts"
            _copy_report_billing_fields(_read_report_status_payload(run_dir) or {}, recovered)
            _write_report_status_payload(run_dir, recovered)
            return
        payload = _report_status_payload(run_id, status="error", stage=stage, request_id=request_id)
        _copy_report_billing_fields(_read_report_status_payload(run_dir) or {}, payload)
        payload.update(_api_error_payload(exc, request_id=request_id, run_id=run_id, stage=stage))
        payload["status"] = "error"
        _write_report_status_payload(run_dir, payload)
        _write_api_error(
            request_id=request_id,
            method="BACKGROUND",
            path=f"/api/reports/{run_id}",
            run_id=run_id,
            stage=stage,
            exc=exc,
            recovered=False,
        )


def _start_market_day_generation_task(
    *,
    run_id: str,
    run_dir: Path,
    market_date: str,
    request_id: str,
    user_id: int,
) -> None:
    thread = threading.Thread(
        target=_run_market_day_generation_task,
        kwargs={
            "run_id": run_id,
            "run_dir": run_dir,
            "market_date": market_date,
            "request_id": request_id,
            "user_id": user_id,
        },
        daemon=True,
        name=f"market-day-{run_id[:8]}",
    )
    thread.start()


def _run_market_day_generation_task(
    *,
    run_id: str,
    run_dir: Path,
    market_date: str,
    request_id: str,
    user_id: int,
) -> None:
    stage = "queued"
    try:
        stage = "market_day_agent"
        _write_market_day_status(run_id, run_dir, status="running", stage=stage, request_id=request_id)
        report = run_market_day_agent(market_date)
        report["run_id"] = run_id
        report["market_date"] = market_date
        report["status_url"] = f"/api/market-day/reports/{run_id}/status"
        report["report_url"] = f"/api/market-day/reports/{run_id}/{MARKET_DAY_REPORT_NAME}"

        stage = "write_market_day_report"
        _write_market_day_status(run_id, run_dir, status="running", stage=stage, request_id=request_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / MARKET_DAY_REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        done = _market_day_status_payload(run_id, status="done", stage="done", request_id=request_id)
        done["market_date"] = market_date
        done["user_id"] = user_id
        done["billing_status"] = "ready_to_charge"
        done["report"] = report
        _write_market_day_status_payload(run_dir, done)
        _prune_market_day_reports()
        if _is_today_report_date(market_date):
            try:
                create_ai_report_email_campaign(AUTH_DB, report_type="market_day", report=report)
                UPDATE_EMAIL_QUEUE_WAKE.set()
            except Exception as exc:
                _write_api_error(
                    request_id=request_id,
                    method="BACKGROUND",
                    path=f"/api/market-day/reports/{run_id}",
                    run_id=run_id,
                    stage="market_day_email_campaign",
                    exc=exc,
                    recovered=True,
                )
    except Exception as exc:
        payload = _market_day_status_payload(run_id, status="error", stage=stage, request_id=request_id)
        payload.update(_api_error_payload(exc, request_id=request_id, run_id=run_id, stage=stage))
        payload["status"] = "error"
        _write_market_day_status_payload(run_dir, payload)
        _write_api_error(
            request_id=request_id,
            method="BACKGROUND",
            path=f"/api/market-day/reports/{run_id}",
            run_id=run_id,
            stage=stage,
            exc=exc,
            recovered=False,
        )


def _market_day_status_payload(run_id: str, *, status: str, stage: str, request_id: str = "") -> dict:
    return {
        "run_id": run_id,
        "status": status,
        "stage": stage,
        "status_url": f"/api/market-day/reports/{run_id}/status",
        "report_url": f"/api/market-day/reports/{run_id}/{MARKET_DAY_REPORT_NAME}",
        "request_id": request_id,
    }


def _write_market_day_status(run_id: str, run_dir: Path, *, status: str, stage: str, request_id: str = "") -> None:
    _write_market_day_status_payload(run_dir, _market_day_status_payload(run_id, status=status, stage=stage, request_id=request_id))


def _write_market_day_status_payload(run_dir: Path, payload: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / REPORT_STATUS_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_market_day_status_payload(run_dir: Path) -> dict | None:
    status_path = run_dir / REPORT_STATUS_NAME
    if not status_path.exists():
        return None
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _ai_research_status_payload(run_id: str, *, status: str, stage: str, request_id: str = "") -> dict:
    return {
        "run_id": run_id,
        "status": status,
        "stage": stage,
        "status_url": f"/api/ai-research/reports/{run_id}/status",
        "report_url": f"/api/ai-research/reports/{run_id}/{AI_RESEARCH_REPORT_NAME}",
        "request_id": request_id,
    }


def _write_ai_research_status_payload(run_dir: Path, payload: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / REPORT_STATUS_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_ai_research_status_payload(run_dir: Path) -> dict | None:
    status_path = run_dir / REPORT_STATUS_NAME
    if not status_path.exists():
        return None
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _read_report_status_payload(run_dir: Path) -> dict | None:
    status_path = run_dir / REPORT_STATUS_NAME
    if not status_path.exists():
        return None
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _report_status_payload(run_id: str, *, status: str, stage: str, request_id: str = "") -> dict:
    return {
        "run_id": run_id,
        "status": status,
        "stage": stage,
        "status_url": f"/api/reports/{run_id}/status",
        "manifest_url": f"/api/reports/{run_id}/{REPORT_MANIFEST_NAME}",
        "research_debug_url": f"/api/reports/{run_id}/{RESEARCH_DEBUG_NAME}",
        "research_presenter_url": f"/api/reports/{run_id}/{RESEARCH_PRESENTER_NAME}",
        "request_id": request_id,
    }


def _write_report_status(run_id: str, run_dir: Path, *, status: str, stage: str, request_id: str = "") -> None:
    payload = _report_status_payload(run_id, status=status, stage=stage, request_id=request_id)
    _copy_report_billing_fields(_read_report_status_payload(run_dir) or {}, payload)
    _write_report_status_payload(run_dir, payload)


def _write_report_status_payload(run_dir: Path, payload: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / REPORT_STATUS_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _copy_report_billing_fields(source: dict, target: dict) -> None:
    for key in ("user_id", "billing_status", "charged_at"):
        if key in source and key not in target:
            target[key] = source[key]


def _recover_report_manifest(run_id: str, run_dir: Path | None) -> dict | None:
    if not run_id or run_dir is None or not run_dir.exists():
        return None
    _ensure_report_aliases(run_dir)
    manifest_path = run_dir / REPORT_MANIFEST_NAME
    manifest = _manifest_from_run_dir(run_id, run_dir)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if not isinstance(manifest, dict) or not manifest.get("reports"):
        return None
    return manifest


def _api_error_payload(exc: Exception, *, request_id: str, run_id: str = "", stage: str = "") -> dict:
    if isinstance(exc, MarketDayPayloadError):
        return {
            "error": str(exc),
            "detail": str(exc),
            "code": "MARKET_DAY_PAYLOAD_INVALID",
            "retryable": False,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
        }
    if isinstance(exc, AIResearchPayloadError):
        return {
            "error": str(exc),
            "detail": str(exc),
            "code": "AI_RESEARCH_PAYLOAD_INVALID",
            "retryable": False,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
        }
    if isinstance(exc, TradeParsingError):
        payload = {
            "error": exc.user_message,
            "detail": _trade_parsing_error_detail(exc),
            "code": exc.code,
            "retryable": exc.retryable,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
        }
        if exc.retry_after is not None:
            payload["retry_after"] = exc.retry_after
        return payload
    if isinstance(exc, OpenAIAgentError):
        return {
            "error": exc.user_message,
            "detail": _openai_agent_error_detail(exc),
            "code": exc.code,
            "retryable": exc.retryable,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
        }
    if isinstance(exc, FinalWangAgentError):
        return {
            "error": exc.user_message,
            "detail": _redact_sensitive(exc.detail),
            "code": exc.code,
            "retryable": exc.retryable,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
        }
    if isinstance(exc, MarketDayAgentError):
        return {
            "error": exc.user_message,
            "detail": _redact_sensitive(exc.detail),
            "code": exc.code,
            "retryable": exc.retryable,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
        }
    return {
        "error": "Internal Server Error",
        "detail": _redact_sensitive(str(exc)),
        "request_id": request_id,
        "run_id": run_id,
        "stage": stage,
    }


def _api_error_status(exc: Exception, fallback: int = 500) -> int:
    if isinstance(exc, TradeParsingError):
        if exc.status_code == 429:
            return 429
        if exc.status_code in {400, 401, 403, 404}:
            return 502
        if exc.status_code and 500 <= exc.status_code <= 599:
            return 503
        return 503 if exc.retryable else 502
    if isinstance(exc, OpenAIAgentError):
        if exc.status_code == 429:
            return 429
        if exc.status_code in {400, 401, 403, 404}:
            return 502
        if exc.status_code and 500 <= exc.status_code <= 599:
            return 503
        return 503 if exc.retryable else 502
    if isinstance(exc, FinalWangAgentError):
        if exc.status_code == 429:
            return 429
        if exc.status_code in {400, 401, 403, 404}:
            return 502
        if exc.status_code and 500 <= exc.status_code <= 599:
            return 503
        return 503 if exc.retryable else 502
    return fallback


def _trade_parsing_error_detail(exc: TradeParsingError) -> str:
    if exc.status_code == 429:
        return "DeepSeek 识别请求过于频繁，已重试后仍被限流"
    if exc.status_code in {500, 502, 503, 504}:
        return f"DeepSeek 识别服务临时异常（HTTP {exc.status_code}），已重试后仍失败"
    if exc.status_code:
        return f"DeepSeek 识别请求失败（HTTP {exc.status_code}）"
    return "DeepSeek 识别请求失败"


def _openai_agent_error_detail(exc: OpenAIAgentError) -> str:
    if exc.status_code == 429:
        return "OpenAI 请求过于频繁，已重试后仍被限流"
    if exc.status_code in {500, 502, 503, 504}:
        return f"OpenAI 服务临时异常（HTTP {exc.status_code}），请稍后重试"
    if exc.status_code:
        return f"OpenAI 请求失败（HTTP {exc.status_code}）"
    return "OpenAI 请求失败"


def _write_api_error(
    *,
    request_id: str,
    method: str,
    path: str,
    run_id: str,
    stage: str,
    exc: Exception,
    recovered: bool,
) -> None:
    try:
        API_ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "time": datetime.now(CN_TZ).isoformat(),
            "method": method,
            "path": path,
            "request_id": request_id,
            "run_id": run_id,
            "stage": stage,
            "recovered": recovered,
            "exception": _redact_sensitive(repr(exc)),
            "traceback": _redact_sensitive(traceback.format_exc()),
        }
        with API_ERROR_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        print(f"[warn] failed to write API error log for {request_id}", flush=True)


def _write_api_event(event: str, payload: dict) -> None:
    try:
        API_ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        record = {"time": datetime.now(CN_TZ).isoformat(), "event": event, **payload}
        with (BASE_DIR / "work" / "api_events.log").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        print(f"[warn] failed to write API event log: {event}", flush=True)


def _redact_sensitive(text: str) -> str:
    redacted = str(text or "")
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_PROXY_URL"):
        value = os.getenv(key, "")
        if value:
            redacted = redacted.replace(value, "<redacted>")
    redacted = re.sub(r"Bearer\s+[A-Za-z0-9._~+/=-]+", "Bearer <redacted>", redacted)
    redacted = re.sub(r"sk-[A-Za-z0-9._~+/=-]+", "<redacted>", redacted)
    return redacted


def _jinshuju_checkout_url(*, order: dict, user: dict, package_id: str) -> str:
    form_url = _jinshuju_form_url(package_id)
    field_map = _jinshuju_checkout_field_map()
    query_params: dict[str, str] = {}
    values = {
        "order": str(order.get("order_no") or ""),
        "email": str(user.get("email") or ""),
        "package": package_id,
        "user": str(user.get("id") or ""),
        "plan": str(order.get("plan_name") or ""),
        "amount": _yuan_amount(int(order.get("amount_cents") or 0)),
    }
    for key, field_name in field_map.items():
        if field_name and values.get(key):
            query_params[field_name] = values[key]
    return _append_query_params(form_url, query_params)


def _jinshuju_form_url(package_id: str = "") -> str:
    package_key = re.sub(r"[^A-Z0-9_]", "_", (package_id or "").upper())
    form_url = os.getenv(f"JINSHUJU_FORM_URL_{package_key}", "").strip() if package_key else ""
    form_url = form_url or os.getenv("JINSHUJU_FORM_URL", "").strip()
    if not form_url:
        raise AuthError("金数据收款表单未配置，请设置 JINSHUJU_FORM_URL", 500)
    if not form_url.startswith(("http://", "https://")):
        raise AuthError("JINSHUJU_FORM_URL 必须是完整的金数据表单链接", 500)
    return form_url


def _jinshuju_checkout_field_map() -> dict[str, str]:
    return {
        "order": os.getenv("JINSHUJU_ORDER_FIELD", "field_1").strip(),
        "email": os.getenv("JINSHUJU_EMAIL_FIELD", "field_2").strip(),
        "package": os.getenv("JINSHUJU_PACKAGE_FIELD", "field_3").strip(),
        "user": os.getenv("JINSHUJU_USER_FIELD", "field_4").strip(),
        "plan": os.getenv("JINSHUJU_PLAN_FIELD", "").strip(),
        "amount": os.getenv("JINSHUJU_AMOUNT_FIELD", "").strip(),
    }


def _append_query_params(url: str, params: dict[str, str]) -> str:
    if not params:
        return url
    separator = "&" if urlparse(url).query else "?"
    return f"{url}{separator}{urlencode(params)}"


def _process_jinshuju_payment_webhook(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise AuthError("金数据回调格式不正确", 400)
    entry = payload.get("entry")
    if not isinstance(entry, dict):
        entry = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    _assert_jinshuju_form_allowed(payload)
    field_map = _jinshuju_checkout_field_map()
    order_no = _jinshuju_entry_value(entry, field_map["order"])
    payer_email = _jinshuju_entry_value(entry, field_map["email"])
    total_amount = _jinshuju_total_amount(entry)
    provider_trade_no = _jinshuju_provider_trade_no(payload, entry)
    if not order_no:
        raise AuthError(f"金数据回调缺少订单号字段：{field_map['order']}", 400)
    if not total_amount:
        raise AuthError("金数据回调缺少支付金额 total_price", 400)
    order = mark_order_paid_by_order_no(
        AUTH_DB,
        order_no=order_no,
        total_amount=total_amount,
        provider_trade_no=provider_trade_no,
        payment_provider="jinshuju",
        payer_email=payer_email,
    )
    return {
        "order": order,
        "provider_trade_no": provider_trade_no,
        "payer_email": payer_email,
    }


def _assert_jinshuju_form_allowed(payload: dict) -> None:
    expected = os.getenv("JINSHUJU_FORM_TOKEN", "").strip()
    if not expected:
        return
    allowed = {item.strip() for item in expected.split(",") if item.strip()}
    actual = payload.get("form")
    candidates: set[str] = set()
    if isinstance(actual, dict):
        for key in ("token", "id", "name"):
            if actual.get(key):
                candidates.add(str(actual.get(key)).strip())
    elif actual:
        candidates.add(str(actual).strip())
    if candidates.isdisjoint(allowed):
        raise AuthError("金数据表单来源不匹配", 401)


def _jinshuju_total_amount(entry: dict) -> str:
    value = _first_nested_value(
        entry,
        ("total_price",),
        ("totalPrice",),
        ("total_amount",),
        ("amount",),
        ("payment", "total_price"),
        ("payment", "total_amount"),
    )
    return _normalize_jinshuju_amount(value)


def _jinshuju_provider_trade_no(payload: dict, entry: dict) -> str:
    form = payload.get("form")
    if isinstance(form, dict):
        form_id = str(form.get("token") or form.get("id") or form.get("name") or "").strip()
    else:
        form_id = str(form or "").strip()
    serial = _first_nested_value(
        entry,
        ("serial_number",),
        ("serialNumber",),
        ("id",),
        ("entry_id",),
        ("entryId",),
    )
    serial_text = str(serial or "").strip()
    if not serial_text:
        serial_text = uuid4().hex
    return f"jinshuju:{form_id}:{serial_text}"[:120]


def _jinshuju_entry_value(entry: dict, field_name: str) -> str:
    field_name = (field_name or "").strip()
    if not field_name:
        return ""
    return _stringify_jinshuju_value(entry.get(field_name))


def _first_nested_value(data: dict, *paths: tuple[str, ...]) -> object:
    for path in paths:
        current: object = data
        for key in path:
            if not isinstance(current, dict) or key not in current:
                current = None
                break
            current = current.get(key)
        if current not in (None, ""):
            return current
    return ""


def _stringify_jinshuju_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("value", "text", "name", "label"):
            if key in value:
                text = _stringify_jinshuju_value(value.get(key))
                if text:
                    return text
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, list):
        parts = []
        for item in value:
            text = _stringify_jinshuju_value(item)
            if text:
                parts.append(text)
        return ",".join(parts).strip()
    return str(value).strip()


def _normalize_jinshuju_amount(value: object) -> str:
    text = _stringify_jinshuju_value(value)
    if not text:
        return ""
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return ""
    return match.group(0)


def _alipay_trade_precreate(order: dict) -> dict:
    config = _alipay_config()
    biz_content = {
        "out_trade_no": order["order_no"],
        "total_amount": _yuan_amount(int(order["amount_cents"])),
        "subject": order["plan_name"],
        "timeout_express": os.getenv("ALIPAY_TIMEOUT_EXPRESS", "15m").strip() or "15m",
    }
    params = {
        "app_id": config["app_id"],
        "method": "alipay.trade.precreate",
        "format": "JSON",
        "charset": "utf-8",
        "sign_type": "RSA2",
        "timestamp": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "version": "1.0",
        "notify_url": config["notify_url"],
        "biz_content": json.dumps(biz_content, ensure_ascii=False, separators=(",", ":")),
    }
    params["sign"] = _alipay_sign(params, config["private_key"])
    response = requests.post(config["gateway"], data=params, timeout=20)
    try:
        payload = response.json()
    except Exception as exc:
        raise AuthError(f"支付宝接口返回异常：HTTP {response.status_code}", 502) from exc
    node = payload.get("alipay_trade_precreate_response") or {}
    if node.get("code") != "10000":
        message = node.get("sub_msg") or node.get("msg") or "支付宝预下单失败"
        raise AuthError(message, 502)
    qr_code = str(node.get("qr_code") or "")
    if not qr_code:
        raise AuthError("支付宝未返回支付二维码", 502)
    return {
        "qr_code": qr_code,
        "qr_image": _qr_data_url(qr_code),
        "expires_in": 15 * 60,
    }


def _alipay_config() -> dict[str, str]:
    app_id = os.getenv("ALIPAY_APP_ID", "").strip()
    private_key = _normalize_private_key(os.getenv("ALIPAY_APP_PRIVATE_KEY", ""))
    public_key = _normalize_public_key(os.getenv("ALIPAY_PUBLIC_KEY", ""))
    notify_url = os.getenv("ALIPAY_NOTIFY_URL", "").strip()
    sandbox = os.getenv("ALIPAY_SANDBOX", "0").strip().lower() in {"1", "true", "yes", "on"}
    gateway = os.getenv("ALIPAY_GATEWAY", "").strip()
    if not gateway:
        gateway = "https://openapi-sandbox.dl.alipaydev.com/gateway.do" if sandbox else "https://openapi.alipay.com/gateway.do"
    missing = []
    if not app_id:
        missing.append("ALIPAY_APP_ID")
    if not private_key:
        missing.append("ALIPAY_APP_PRIVATE_KEY")
    if not public_key:
        missing.append("ALIPAY_PUBLIC_KEY")
    if not notify_url:
        missing.append("ALIPAY_NOTIFY_URL")
    if missing:
        raise AuthError(f"支付宝支付未配置完整，请检查 {', '.join(missing)}", 500)
    return {"app_id": app_id, "private_key": private_key, "public_key": public_key, "notify_url": notify_url, "gateway": gateway}


def _alipay_sign(params: dict[str, object], private_key: str) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_private_key(private_key.encode("utf-8"), password=None)
    signature = key.sign(_alipay_sign_content(params).encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(signature).decode("ascii")


def _alipay_verify_payload(payload: dict[str, str]) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    signature = payload.get("sign", "")
    if not signature:
        return False
    public_key = _alipay_config()["public_key"]
    key = serialization.load_pem_public_key(public_key.encode("utf-8"))
    try:
        key.verify(base64.b64decode(signature), _alipay_sign_content(payload).encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError):
        return False


def _alipay_sign_content(params: dict[str, object]) -> str:
    items = []
    for key in sorted(params):
        if key in {"sign", "sign_type"}:
            continue
        value = params[key]
        if value is None or value == "":
            continue
        items.append(f"{key}={value}")
    return "&".join(items)


def _normalize_private_key(value: str) -> str:
    text = (value or "").strip().replace("\\n", "\n")
    if not text:
        return ""
    if "BEGIN" in text:
        return text
    return f"-----BEGIN RSA PRIVATE KEY-----\n{text}\n-----END RSA PRIVATE KEY-----"


def _normalize_public_key(value: str) -> str:
    text = (value or "").strip().replace("\\n", "\n")
    if not text:
        return ""
    if "BEGIN" in text:
        return text
    return f"-----BEGIN PUBLIC KEY-----\n{text}\n-----END PUBLIC KEY-----"


def _yuan_amount(amount_cents: int) -> str:
    return f"{(Decimal(int(amount_cents)) / Decimal(100)).quantize(Decimal('0.01'))}"


def _qr_data_url(value: str) -> str:
    import io
    import qrcode

    image = qrcode.make(value)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _resolve_report_file(run_id: str, run_dir: Path, filename: str) -> Path:
    report_path = run_dir / filename
    if filename == RESEARCH_PRESENTER_NAME:
        if report_path.exists() and _is_legacy_presenter(report_path):
            report_path.unlink(missing_ok=True)
        _copy_first_artifact_if_missing(run_dir, RESEARCH_PRESENTER_NAME, "*.presenter.json")
        if not report_path.exists() and run_dir.exists() and run_dir.is_dir():
            _write_legacy_presenter_if_missing(run_id, run_dir, report_path)
        return report_path if report_path.exists() else (_first_report_artifact(run_dir, "*.presenter.json") or report_path)
    if report_path.exists() and report_path.is_file():
        return report_path
    if not run_dir.exists() or not run_dir.is_dir():
        return report_path

    if filename == RESEARCH_DEBUG_NAME:
        _copy_first_artifact_if_missing(run_dir, RESEARCH_DEBUG_NAME, "*.debug.json")
        return report_path if report_path.exists() else (_first_report_artifact(run_dir, "*.debug.json") or report_path)
    if filename == REPORT_MANIFEST_NAME:
        _ensure_report_aliases(run_dir)
        manifest_path = run_dir / REPORT_MANIFEST_NAME
        manifest = _manifest_from_run_dir(run_id, run_dir)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest_path
    return report_path


def _ensure_report_aliases(run_dir: Path) -> None:
    _copy_first_artifact_if_missing(run_dir, RESEARCH_PRESENTER_NAME, "*.presenter.json")
    _copy_first_artifact_if_missing(run_dir, RESEARCH_DEBUG_NAME, "*.debug.json")


def _copy_first_artifact_if_missing(run_dir: Path, alias_name: str, pattern: str) -> None:
    alias_path = run_dir / alias_name
    if alias_path.exists():
        return
    source = _first_report_artifact(run_dir, pattern)
    if source:
        alias_path.write_bytes(source.read_bytes())


def _is_legacy_presenter(path: Path) -> bool:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(payload, dict) and payload.get("presenter_contract") == "legacy_html_adapter_v1"


def _is_presenter_report_file(path: Path) -> bool:
    return path.name == RESEARCH_PRESENTER_NAME or path.name.endswith(".presenter.json")


def _normalize_presenter_score_file(path: Path) -> None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(payload, dict):
        return
    items = (((payload.get("review") or {}).get("scores") or {}).get("items") or [])
    if not isinstance(items, list):
        return
    use_hundred_scale = any(
        (score := _raw_numeric_score(item.get("value"))) is not None and score > 10
        for item in items
        if isinstance(item, dict)
    )
    changed = False
    for item in items:
        if not isinstance(item, dict) or "value" not in item:
            continue
        normalized = _normalize_ten_point_score(item.get("value"), force_hundred_scale=use_hundred_scale)
        if normalized is None or normalized == item.get("value"):
            continue
        item["value"] = normalized
        changed = True
    if changed:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _raw_numeric_score(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    elif isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value)
        if not match:
            return None
        return float(match.group(0))
    return None


def _normalize_ten_point_score(value, *, force_hundred_scale: bool = False) -> float | int | None:
    score = _raw_numeric_score(value)
    if score is None:
        return None
    if force_hundred_scale or score > 10:
        score = score / 10
    score = max(0.0, min(10.0, score))
    rounded = round(score, 1)
    return int(rounded) if rounded.is_integer() else rounded


def _write_legacy_presenter_if_missing(run_id: str, run_dir: Path, output_path: Path) -> None:
    html_path = _first_report_artifact(run_dir, "*.html")
    if not html_path or html_path.name == "index.html":
        return
    try:
        html_text = html_path.read_text(encoding="utf-8")
    except Exception:
        return
    presenter = _legacy_html_presenter(run_id, html_text)
    output_path.write_text(json.dumps(presenter, ensure_ascii=False, indent=2), encoding="utf-8")


def _legacy_html_presenter(run_id: str, html_text: str) -> dict:
    title = _strip_html(_first_match(html_text, r"<h1[^>]*>(.*?)</h1>")) or _report_title_from_stem(run_id)
    summary = _strip_html(_first_match(html_text, r'<p class="summary-text">(.*?)</p>')) or "原始报告已生成复盘结论，请结合交易逻辑、题材分析和同行对比查看。"
    score = _safe_int(_strip_html(_first_match(html_text, r'<div class="score-main">(.*?)</div>')))
    rating = _strip_html(_first_match(html_text, r'<div class="rating">(.*?)</div>'))
    sections = _legacy_sections(html_text)
    conclusion = _pick_section(sections, "AI 复盘结论") or summary
    route = _pick_section(sections, "最佳交易路线对比")
    exam = _pick_section(sections, "交易体检")
    chain = _pick_section(sections, "产业链与个股定位")
    emotion = _pick_section(sections, "市场情绪与行为显微镜")
    advice = _pick_section(sections, "AI 教练总结与建议")
    market = _pick_section(sections, "大盘、板块与个股共振")
    logic_text = "\n\n".join(part for part in [conclusion, route, exam] if part).strip()
    theme_text = "\n\n".join(part for part in [chain, emotion, market] if part).strip()
    peer_items = _legacy_peer_items(html_text)
    return {
        "presenter_contract": "legacy_html_adapter_v1",
        "review": {
            "verdict": {"text": summary},
            "scores": {"items": [{"key": "total", "label": "综合评分", "value": score}]},
            "judgments": {"items": []},
            "items": [
                {"key": "legacyConclusion", "label": "AI 复盘结论", "text": conclusion},
                {"key": "legacyRoute", "label": "最佳交易路线", "text": route or "原始报告未提供最佳路线对比。"},
                {"key": "legacyExam", "label": "交易体检", "text": exam or "原始报告未提供交易体检。"},
                {"key": "legacyRating", "label": "交易评级", "text": rating or "原始报告未提供交易评级。"},
            ],
            "nextActions": {
                "text": advice or "原始报告未提供 AI 教练建议。",
                "items": [{"text": advice}] if advice else [],
            },
        },
        "bestChoice": {"available": bool(peer_items), "name": peer_items[0]["name"] if peer_items else None, "summary": None, "ranking": peer_items},
        "companyComparison": {"shortTermCapitalRanking": peer_items, "industryValueRanking": [], "summary": ""},
        "tradeLogic": {"summary": "交易逻辑", "text": logic_text or summary},
        "themeAnalysis": {
            "industryChain": {"nodes": _legacy_chain_nodes(chain)},
            "profitFlow": {"text": theme_text or "原始报告未提供题材分析。"},
        },
    }


def _legacy_sections(html_text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    for raw_title, raw_body in re.findall(r'<h2 class="section-title">.*?</span>(.*?)</h2>(.*?)(?=<h2 class="section-title">|</section>|<footer)', html_text, flags=re.S):
        title = _strip_html(raw_title)
        body = _strip_html(raw_body)
        if title and body:
            sections[title] = body
    return sections


def _legacy_peer_items(html_text: str) -> list[dict]:
    if not any(keyword in html_text for keyword in ("同行对比", "相关公司比较", "公司比较", "同行标的")):
        return []
    rows = re.findall(r"<tr><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td></tr>", html_text, flags=re.S)
    items = []
    for index, row in enumerate(rows[:6], start=1):
        name = _strip_html(row[0])
        reason = " / ".join(_strip_html(value) for value in row[1:] if _strip_html(value))
        if name:
            items.append({"rank": index, "name": name, "reason": reason})
    if items:
        return items
    tags = [_strip_html(value) for value in re.findall(r'<div class="tag">(.*?)</div>|<span class="tag">(.*?)</span>', html_text, flags=re.S) for value in value if value]
    return [{"rank": index + 1, "name": tag, "reason": "原始报告标签"} for index, tag in enumerate(tags[:6])]


def _legacy_chain_nodes(text: str) -> list[dict]:
    if not text:
        return []
    names = [_strip_html(value) for value in re.findall(r"<b>(.*?)</b>", text, flags=re.S)]
    if not names:
        names = [part.strip() for part in re.split(r"[→\n]+", text) if part.strip()]
    return [{"name": name, "current": index == 1} for index, name in enumerate(names[:6])]


def _pick_section(sections: dict[str, str], key: str) -> str:
    for title, body in sections.items():
        if key in title:
            return body
    return ""


def _first_match(text: str, pattern: str) -> str:
    match = re.search(pattern, text, flags=re.S)
    return match.group(1) if match else ""


def _strip_html(value: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", value or "", flags=re.I)
    text = re.sub(r"</(p|div|li|tr|h[1-6])>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _safe_int(value: str) -> int:
    match = re.search(r"-?\d+", str(value or ""))
    return int(match.group(0)) if match else 0


def _first_report_artifact(run_dir: Path, pattern: str) -> Path | None:
    matches = sorted(path for path in run_dir.glob(pattern) if path.is_file())
    return matches[0] if matches else None


def _manifest_from_run_dir(run_id: str, run_dir: Path) -> dict:
    reports = []
    html_files = sorted(path for path in run_dir.glob("*.html") if path.is_file() and path.name != "index.html")
    for html_path in html_files:
        debug_path = html_path.with_suffix(".debug.json")
        presenter_path = html_path.with_suffix(".presenter.json")
        metadata = _report_metadata_from_debug(debug_path)
        html_url = f"/api/reports/{run_id}/{html_path.name}"
        debug_url = f"/api/reports/{run_id}/{debug_path.name}" if debug_path.exists() else ""
        presenter_url = f"/api/reports/{run_id}/{presenter_path.name}" if presenter_path.exists() else ""
        if not debug_url and (run_dir / RESEARCH_DEBUG_NAME).exists():
            debug_url = f"/api/reports/{run_id}/{RESEARCH_DEBUG_NAME}"
        if not presenter_url and (run_dir / RESEARCH_PRESENTER_NAME).exists():
            presenter_url = f"/api/reports/{run_id}/{RESEARCH_PRESENTER_NAME}"
        reports.append(
            {
                "title": _report_title_from_stem(html_path.stem),
                "rating": "",
                "score": 0,
                "trade_type": "",
                "requested_research_model_tier": metadata["requested_tier"],
                "research_model_tier": metadata["tier"],
                "actual_research_model_tier": metadata["tier"],
                "wang_model": metadata["wang_model"],
                "url": html_url,
                "html_url": html_url,
                "debug_url": debug_url,
                "presenter_url": presenter_url,
            }
        )
    return _manifest_payload(run_id, reports)


def _report_metadata_from_debug(path: Path) -> dict[str, str]:
    fallback = {"requested_tier": "standard", "tier": "standard", "wang_model": "final_wang_agent"}
    if not path.exists():
        return fallback
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return fallback
    research_model = data.get("research_model") if isinstance(data, dict) else {}
    if not isinstance(research_model, dict):
        return fallback
    requested_research_model = data.get("requested_research_model") if isinstance(data, dict) else {}
    requested_tier = normalize_research_model_tier(requested_research_model.get("tier")) if isinstance(requested_research_model, dict) else fallback["requested_tier"]
    tier = normalize_research_model_tier(research_model.get("tier"))
    default_model = "gpt-5.5" if tier == "better" else "gpt-4.1"
    model = str(research_model.get("model") or default_model)
    return {
        "requested_tier": requested_tier,
        "tier": tier,
        "wang_model": str(research_model.get("wang_model") or model),
    }


def _report_title_from_stem(stem: str) -> str:
    parts = stem.split("_")
    if len(parts) >= 2:
        return f"{parts[0]} {parts[1]}"
    return stem


def _report_manifest(run_id: str, results: list) -> dict:
    reports = []
    for result in results:
        html_url = f"/api/reports/{run_id}/{result.output.name}"
        debug_url = f"/api/reports/{run_id}/{result.output.with_suffix('.debug.json').name}"
        presenter_url = f"/api/reports/{run_id}/{result.output.with_suffix('.presenter.json').name}"
        reports.append(
            {
                "title": result.title,
                "rating": result.rating,
                "score": result.score,
                "trade_type": result.trade_type,
                "requested_research_model_tier": getattr(result, "requested_research_model_tier", getattr(result, "research_model_tier", "standard")),
                "research_model_tier": getattr(result, "research_model_tier", "standard"),
                "actual_research_model_tier": getattr(result, "research_model_tier", "standard"),
                "wang_model": getattr(result, "wang_model", "gpt-4.1"),
                "url": html_url,
                "html_url": html_url,
                "debug_url": debug_url,
                "presenter_url": presenter_url,
            }
        )
    return _manifest_payload(run_id, reports)


def _manifest_payload(run_id: str, reports: list[dict]) -> dict:
    first = reports[0] if reports else {}
    manifest_url = f"/api/reports/{run_id}/{REPORT_MANIFEST_NAME}"
    return {
        "run_id": run_id,
        "count": len(reports),
        "reports": reports,
        "index_url": f"/api/reports/{run_id}/index.html",
        "manifest_url": manifest_url,
        "presenter_manifest_url": manifest_url,
        "html_url": first.get("html_url", ""),
        "presenter_url": first.get("presenter_url", ""),
        "debug_url": first.get("debug_url", ""),
        "requested_research_model_tier": first.get("requested_research_model_tier", first.get("research_model_tier", "standard")),
        "research_model_tier": first.get("research_model_tier", "standard"),
        "actual_research_model_tier": first.get("actual_research_model_tier", first.get("research_model_tier", "standard")),
        "wang_model": first.get("wang_model", "final_wang_agent"),
        "research_debug_url": f"/api/reports/{run_id}/{RESEARCH_DEBUG_NAME}",
        "research_presenter_url": f"/api/reports/{run_id}/{RESEARCH_PRESENTER_NAME}",
    }


def _recent_report_summaries(*, limit: int = 30, user_id: int) -> list[dict]:
    if not REPORT_DIR.exists():
        return []
    items: list[dict] = []
    for run_dir in REPORT_DIR.iterdir():
        if not run_dir.is_dir():
            continue
        status_payload = _read_report_status_payload(run_dir) or {}
        if int(status_payload.get("user_id") or 0) != user_id:
            continue
        manifest = _recover_report_manifest(run_dir.name, run_dir)
        if not manifest:
            continue
        first = (manifest.get("reports") or [{}])[0]
        try:
            updated_at = datetime.fromtimestamp(run_dir.stat().st_mtime, tz=CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            updated_at = ""
        items.append(
            {
                "run_id": run_dir.name,
                "title": _recent_report_title(run_dir, first),
                "rating": first.get("rating") or "",
                "score": first.get("score") or 0,
                "status": "done",
                "created_at": updated_at,
                "report_route": f"/review/report/{run_dir.name}",
                "html_url": manifest.get("html_url") or first.get("html_url") or "",
                "presenter_url": manifest.get("presenter_url") or first.get("presenter_url") or "",
                "has_presenter": bool(manifest.get("presenter_url") or first.get("presenter_url")),
                "research_model_tier": manifest.get("research_model_tier") or first.get("research_model_tier") or "standard",
            }
        )
    items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return items[:limit]


def _user_can_access_review_report(run_dir: Path, user: dict) -> bool:
    owner_id = int((_read_report_status_payload(run_dir) or {}).get("user_id") or 0)
    return owner_id == int(user["id"])


def _watch_plans_for_user(plans: list[AlertPlan], *, user_id: int) -> list[AlertPlan]:
    return [plan for plan in plans if int(plan.user_id or 0) == user_id]


def _normalized_report_date(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return normalize_market_date(text)
    except (TypeError, ValueError):
        return ""


def _market_day_report_date(report: dict) -> str:
    body = report.get("report") if isinstance(report.get("report"), dict) else {}
    return _normalized_report_date(report.get("market_date") or report.get("marketDate") or body.get("marketDate"))


def _ai_research_report_date(report: dict) -> str:
    return _normalized_report_date(report.get("research_date") or report.get("date"))


def _is_today_report_date(report_date: str) -> bool:
    return _normalized_report_date(report_date) == datetime.now(CN_TZ).date().isoformat()


def _is_free_history_date(report_date: str) -> bool:
    normalized = _normalized_report_date(report_date)
    return bool(normalized) and not _is_today_report_date(normalized)


def _selected_report_date(path: str) -> str:
    values = parse_qs(urlparse(path).query).get("date") or []
    if not values or not str(values[0]).strip():
        return datetime.now(CN_TZ).date().isoformat()
    selected = _normalized_report_date(values[0])
    if not selected:
        raise AuthError("invalid date, expected YYYY-MM-DD", 400)
    return selected


def _dated_report_entries(root: Path, filename: str, date_reader) -> list[dict]:
    if not root.exists():
        return []
    entries: list[dict] = []
    for run_dir in root.iterdir():
        if not run_dir.is_dir():
            continue
        report_path = run_dir / filename
        if not report_path.exists() or not report_path.is_file():
            continue
        try:
            report = _read_json_file(report_path)
            report_date = date_reader(report)
            modified = run_dir.stat().st_mtime
        except Exception:
            continue
        if not report_date:
            continue
        entries.append({
            "run_dir": run_dir,
            "run_id": run_dir.name,
            "report": report,
            "report_date": report_date,
            "modified": modified,
            "recency": (str(report.get("received_at") or "").strip(), modified, run_dir.name),
        })
    entries.sort(key=lambda item: (item["report_date"], item["recency"]), reverse=True)
    return entries


def _latest_dated_report_entries(root: Path, filename: str, date_reader) -> list[dict]:
    latest: dict[str, dict] = {}
    for entry in _dated_report_entries(root, filename, date_reader):
        latest.setdefault(entry["report_date"], entry)
    return [latest[key] for key in sorted(latest, reverse=True)[:DATED_REPORT_RETENTION_DAYS]]


def _prune_dated_reports(root: Path, filename: str, date_reader) -> list[str]:
    with _dated_report_retention_lock:
        root.mkdir(parents=True, exist_ok=True)
        entries = _dated_report_entries(root, filename, date_reader)
        latest_by_date: dict[str, dict] = {}
        for entry in entries:
            latest_by_date.setdefault(entry["report_date"], entry)
        kept_dates = sorted(latest_by_date, reverse=True)[:DATED_REPORT_RETENTION_DAYS]
        keep_dirs = {latest_by_date[report_date]["run_dir"] for report_date in kept_dates}
        for entry in entries:
            run_dir = entry["run_dir"]
            if run_dir not in keep_dirs and run_dir.exists():
                shutil.rmtree(run_dir)
        return kept_dates


def _prune_market_day_reports() -> list[str]:
    return _prune_dated_reports(MARKET_DAY_REPORT_DIR, MARKET_DAY_REPORT_NAME, _market_day_report_date)


def _prune_ai_research_reports() -> list[str]:
    return _prune_dated_reports(AI_RESEARCH_REPORT_DIR, AI_RESEARCH_REPORT_NAME, _ai_research_report_date)


def _available_market_day_dates() -> list[str]:
    return [entry["report_date"] for entry in _latest_dated_report_entries(MARKET_DAY_REPORT_DIR, MARKET_DAY_REPORT_NAME, _market_day_report_date)]


def _available_ai_research_dates() -> list[str]:
    return [entry["report_date"] for entry in _latest_dated_report_entries(AI_RESEARCH_REPORT_DIR, AI_RESEARCH_REPORT_NAME, _ai_research_report_date)]


def _dated_report_list_payload(
    *, reports: list[dict], selected_date: str, available_dates: list[str], user: dict, feature: str, billing_cost: int
) -> dict:
    status = "no_data"
    cost = 0
    if reports:
        run_id = str(reports[0].get("run_id") or "")
        if not _is_today_report_date(selected_date):
            status = "free_history"
        elif has_feature_access(AUTH_DB, user_id=int(user["id"]), feature=feature, related_id=run_id):
            status = "charged"
        else:
            status = "pending_view"
            cost = billing_cost
    return {
        "selected_date": selected_date,
        "available_dates": available_dates[:DATED_REPORT_RETENTION_DAYS],
        "reports": reports[:1],
        "billing_status": status,
        "billing_cost": cost,
        "user": user,
    }


def _recent_market_day_report_summaries(*, limit: int = 30, report_date: str = "") -> list[dict]:
    items: list[dict] = []
    for entry in _latest_dated_report_entries(MARKET_DAY_REPORT_DIR, MARKET_DAY_REPORT_NAME, _market_day_report_date):
        market_date = entry["report_date"]
        if report_date and market_date != report_date:
            continue
        report = entry["report"]
        report_body = report.get("report") if isinstance(report.get("report"), dict) else report
        mainline = report_body.get("mainline") if isinstance(report_body.get("mainline"), dict) else {}
        updated_at = datetime.fromtimestamp(entry["modified"], tz=CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        items.append(
            {
                "run_id": entry["run_id"],
                "title": f"{market_date} AI当日行情",
                "status": "done",
                "created_at": str(report.get("received_at") or updated_at),
                "market_date": market_date,
                "mainline": str(mainline.get("name") or ""),
                "one_line_conclusion": str(report_body.get("oneLineConclusion") or ""),
                "report_route": f"/market-day/report/{entry['run_id']}",
                "report_url": f"/api/market-day/reports/{entry['run_id']}/{MARKET_DAY_REPORT_NAME}",
            }
        )
    return items[:limit]


def _recent_ai_research_report_summaries(*, limit: int = 30, report_date: str = "") -> list[dict]:
    items: list[dict] = []
    for entry in _latest_dated_report_entries(AI_RESEARCH_REPORT_DIR, AI_RESEARCH_REPORT_NAME, _ai_research_report_date):
        research_date = entry["report_date"]
        if report_date and research_date != report_date:
            continue
        report = entry["report"]
        updated_at = datetime.fromtimestamp(entry["modified"], tz=CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        items.append(
            {
                "run_id": entry["run_id"],
                "title": str(report.get("title") or "AI研报"),
                "status": "done",
                "created_at": str(report.get("received_at") or updated_at),
                "research_date": research_date,
                "summary": str(report.get("summary") or ""),
                "source": str(report.get("source") or "automation"),
                "report_route": f"/ai-research/report/{entry['run_id']}",
                "report_url": f"/api/ai-research/reports/{entry['run_id']}/{AI_RESEARCH_REPORT_NAME}",
            }
        )
    return items[:limit]


def _market_day_report_from_push_payload(payload: dict, *, request_id: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("market day report payload must be a JSON object")

    schema_version = _market_day_schema_version(payload.get("schema_version"))
    raw_run_id = str(payload.get("run_id") or "").strip()
    if not raw_run_id or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", raw_run_id):
        raise ValueError("run_id is required and must use only letters, numbers, dot, underscore, or hyphen")

    raw_market_date = str(payload.get("market_date") or "").strip()
    if not raw_market_date:
        raise ValueError("market_date is required")
    market_date = normalize_market_date(raw_market_date)

    body = payload.get("report")
    if not isinstance(body, dict) or not body:
        raise ValueError("report is required and must be a non-empty JSON object")
    if schema_version == MARKET_DAY_SCHEMA_VERSION:
        expected_run_id = f"market-day-{market_date}"
        if raw_run_id != expected_run_id:
            raise MarketDayPayloadError("schema_version 2 run_id must equal market-day-YYYY-MM-DD and match market_date")
        body = _normalize_market_day_v2_report(body, market_date=market_date)

    received_at = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    report = {
        "run_id": raw_run_id,
        "request_id": request_id,
        "received_at": received_at,
        "market_date": market_date,
        "source": "codex_push",
        "report": body,
    }
    if schema_version == MARKET_DAY_SCHEMA_VERSION:
        report["schema_version"] = MARKET_DAY_SCHEMA_VERSION
    return report


def _assert_market_day_push_secret(*, expected: str, provided: str) -> None:
    expected = str(expected or "").strip()
    if not expected:
        raise AuthError("market day report push unavailable", status=503)
    provided = str(provided or "").strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise AuthError("market day report push secret mismatch", status=401)


def _market_day_schema_version(value: object) -> int:
    if isinstance(value, bool):
        raise MarketDayPayloadError("market day schema_version must be 1 or 2")
    if value in (None, "", 1, "1"):
        return 1
    if value in (MARKET_DAY_SCHEMA_VERSION, str(MARKET_DAY_SCHEMA_VERSION)):
        return MARKET_DAY_SCHEMA_VERSION
    raise MarketDayPayloadError("market day schema_version must be 1 or 2")


def _normalize_market_day_v2_report(value: object, *, market_date: str) -> dict:
    if not isinstance(value, dict) or not value:
        raise MarketDayPayloadError("report is required and must be a non-empty JSON object")
    report_market_date = str(value.get("marketDate") or value.get("market_date") or "").strip()
    if report_market_date and normalize_market_date(report_market_date) != market_date:
        raise MarketDayPayloadError("report.marketDate must match market_date")
    beginner_decision = value.get("beginner_decision")
    if not isinstance(beginner_decision, dict):
        raise MarketDayPayloadError("schema_version 2 requires report.beginner_decision")

    normalized = dict(value)
    normalized["beginner_decision"] = _normalize_market_day_beginner_decision(beginner_decision)
    return normalized


def _normalize_market_day_beginner_decision(value: object) -> dict:
    if not isinstance(value, dict):
        raise MarketDayPayloadError("schema_version 2 requires report.beginner_decision")

    stance = str(value.get("stance") or "").strip()
    if stance not in MARKET_DAY_BEGINNER_STANCES:
        raise MarketDayPayloadError("report.beginner_decision.stance is invalid")

    headline = _required_market_day_beginner_text(value.get("headline"), "report.beginner_decision.headline", limit=160)
    what_changed = _normalize_market_day_beginner_text_list(
        value.get("what_changed"),
        "what_changed",
        minimum=1,
        maximum=3,
    )
    primary_focus = _normalize_market_day_beginner_focus(value.get("primary_focus"), "primary_focus", allow_none=True)
    backup_focus = _normalize_market_day_beginner_focus(
        value.get("backup_focus"),
        "backup_focus",
        allow_none=True,
        condition_key="condition",
    )
    if stance == "stand_aside":
        if primary_focus is not None:
            raise MarketDayPayloadError("report.beginner_decision.primary_focus must be null when stance is stand_aside")
        if "明天暂不预设主线" not in headline:
            raise MarketDayPayloadError("report.beginner_decision.headline must state 明天暂不预设主线 when stance is stand_aside")
    elif primary_focus is None:
        raise MarketDayPayloadError("report.beginner_decision.primary_focus is required unless stance is stand_aside")

    continue_conditions = _normalize_market_day_beginner_conditions(
        value.get("continue_conditions"),
        "continue_conditions",
        minimum=0 if stance == "stand_aside" else 1,
        maximum=3,
    )
    stop_conditions = _normalize_market_day_beginner_conditions(
        value.get("stop_conditions"),
        "stop_conditions",
        minimum=1,
        maximum=3,
    )
    timeline = _normalize_market_day_beginner_timeline(value.get("timeline"))
    avoid_actions = _normalize_market_day_beginner_text_list(
        value.get("avoid_actions"),
        "avoid_actions",
        minimum=1,
        maximum=3,
    )
    term_explanations = _normalize_market_day_beginner_term_explanations(value.get("term_explanations"))

    normalized = {
        "stance": stance,
        "headline": headline,
        "what_changed": what_changed,
        "primary_focus": primary_focus,
        "continue_conditions": continue_conditions,
        "stop_conditions": stop_conditions,
        "timeline": timeline,
        "backup_focus": backup_focus,
        "avoid_actions": avoid_actions,
        "term_explanations": term_explanations,
    }
    _validate_market_day_beginner_visible_language(normalized)
    return normalized


def _normalize_market_day_beginner_focus(
    value: object,
    field: str,
    *,
    allow_none: bool,
    condition_key: str = "reason",
) -> dict | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, dict):
        raise MarketDayPayloadError(f"report.beginner_decision.{field} must be an object or null")
    return {
        "name": _required_market_day_beginner_text(
            value.get("name"),
            f"report.beginner_decision.{field}.name",
            limit=80,
        ),
        condition_key: _required_market_day_beginner_text(
            value.get(condition_key),
            f"report.beginner_decision.{field}.{condition_key}",
            limit=240,
        ),
    }


def _normalize_market_day_beginner_conditions(
    value: object,
    field: str,
    *,
    minimum: int,
    maximum: int,
) -> list[dict]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise MarketDayPayloadError(f"report.beginner_decision.{field} must contain {minimum}-{maximum} items")
    result = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise MarketDayPayloadError(f"report.beginner_decision.{field}[{index}] must be an object")
        result.append({
            "time": _required_market_day_beginner_text(
                item.get("time"),
                f"report.beginner_decision.{field}[{index}].time",
                limit=20,
            ),
            "observation": _required_market_day_beginner_text(
                item.get("observation"),
                f"report.beginner_decision.{field}[{index}].observation",
                limit=240,
            ),
            "action": _required_market_day_beginner_text(
                item.get("action"),
                f"report.beginner_decision.{field}[{index}].action",
                limit=160,
            ),
        })
    return result


def _normalize_market_day_beginner_timeline(value: object) -> list[dict]:
    if not isinstance(value, list) or len(value) != len(MARKET_DAY_BEGINNER_TIMES):
        raise MarketDayPayloadError("report.beginner_decision.timeline must contain 09:25, 09:35 and 10:30")
    result = []
    for index, (item, expected_time) in enumerate(zip(value, MARKET_DAY_BEGINNER_TIMES)):
        if not isinstance(item, dict) or str(item.get("time") or "").strip() != expected_time:
            raise MarketDayPayloadError("report.beginner_decision.timeline must be ordered as 09:25, 09:35 and 10:30")
        result.append({
            "time": expected_time,
            "observation": _required_market_day_beginner_text(
                item.get("observation"),
                f"report.beginner_decision.timeline[{index}].observation",
                limit=240,
            ),
            "action": _required_market_day_beginner_text(
                item.get("action"),
                f"report.beginner_decision.timeline[{index}].action",
                limit=160,
            ),
            "if_unmet": _required_market_day_beginner_text(
                item.get("if_unmet"),
                f"report.beginner_decision.timeline[{index}].if_unmet",
                limit=160,
            ),
        })
    return result


def _normalize_market_day_beginner_text_list(
    value: object,
    field: str,
    *,
    minimum: int,
    maximum: int,
) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise MarketDayPayloadError(f"report.beginner_decision.{field} must contain {minimum}-{maximum} items")
    return [
        _required_market_day_beginner_text(
            item,
            f"report.beginner_decision.{field}[{index}]",
            limit=160,
        )
        for index, item in enumerate(value)
    ]


def _normalize_market_day_beginner_term_explanations(value: object) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 12:
        raise MarketDayPayloadError("report.beginner_decision.term_explanations must contain at most 12 items")
    result = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise MarketDayPayloadError(f"report.beginner_decision.term_explanations[{index}] must be an object")
        result.append({
            "term": _required_market_day_beginner_text(
                item.get("term"),
                f"report.beginner_decision.term_explanations[{index}].term",
                limit=40,
            ),
            "plain": _required_market_day_beginner_text(
                item.get("plain"),
                f"report.beginner_decision.term_explanations[{index}].plain",
                limit=240,
            ),
        })
    return result


def _required_market_day_beginner_text(value: object, field: str, *, limit: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise MarketDayPayloadError(f"{field} is required")
    if len(text) > limit:
        raise MarketDayPayloadError(f"{field} must not exceed {limit} characters")
    return text


def _validate_market_day_beginner_visible_language(decision: dict) -> None:
    visible = dict(decision)
    visible.pop("term_explanations", None)
    serialized = json.dumps(visible, ensure_ascii=False)
    for term in MARKET_DAY_BEGINNER_FORBIDDEN_TERMS:
        if term in serialized:
            raise MarketDayPayloadError(f"report.beginner_decision contains prohibited jargon: {term}")
    for phrase in AI_RESEARCH_BEGINNER_FORBIDDEN_ADVICE:
        if phrase in serialized:
            raise MarketDayPayloadError(f"report.beginner_decision contains prohibited investment instruction: {phrase}")
    for phrase in MARKET_DAY_BEGINNER_FORBIDDEN_SCORE_PHRASES:
        if phrase in serialized:
            raise MarketDayPayloadError(f"report.beginner_decision contains prohibited score implication: {phrase}")
    for phrase in MARKET_DAY_BEGINNER_FORBIDDEN_STOCK_PHRASES:
        if phrase in serialized:
            raise MarketDayPayloadError(f"report.beginner_decision contains prohibited stock recommendation: {phrase}")
    for pattern in MARKET_DAY_BEGINNER_SCORE_REGEXES:
        match = pattern.search(serialized)
        if match:
            raise MarketDayPayloadError(
                f"report.beginner_decision contains prohibited score implication: {match.group(0)}"
            )
    code_match = MARKET_DAY_BEGINNER_STOCK_CODE_RE.search(serialized)
    if code_match:
        raise MarketDayPayloadError(
            f"report.beginner_decision contains prohibited stock code: {code_match.group(0)}"
        )
    company_match = _prohibited_beginner_stock_name(serialized)
    if company_match:
        raise MarketDayPayloadError(
            f"report.beginner_decision contains prohibited stock name: {company_match}"
        )


def _prohibited_beginner_stock_name(text: str) -> str:
    context_match = BEGINNER_STOCK_NAME_CONTEXT_RE.search(text)
    if context_match:
        candidate = context_match.group(1)
        if not any(marker in candidate for marker in BEGINNER_GENERIC_TOPIC_MARKERS):
            return candidate
    alias_match = BEGINNER_SHORT_STOCK_ALIAS_RE.search(text)
    if alias_match:
        candidate = alias_match.group("prefix") or alias_match.group("suffix")
        if not any(marker in candidate for marker in BEGINNER_GENERIC_TOPIC_MARKERS):
            return candidate
    company_match = MARKET_DAY_BEGINNER_COMPANY_NAME_RE.search(text)
    if company_match:
        candidate = company_match.group(0)
        if not any(marker in candidate for marker in BEGINNER_GENERIC_TOPIC_MARKERS):
            return candidate
    return ""


def _ai_research_report_from_payload(*, payload: dict, headers: dict[str, str], source_ip: str, request_id: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("AI research payload must be a JSON object")
    if _contains_suspected_encoding_damage(payload):
        raise ValueError("AI research payload contains suspected character encoding damage")
    now = datetime.now(CN_TZ)
    received_at = now.strftime("%Y-%m-%d %H:%M:%S")
    research_date = _first_text(payload.get("research_date"), payload.get("date"), now.strftime("%Y-%m-%d"))
    raw_run_id = _first_text(payload.get("run_id"), payload.get("id"))
    run_id = _safe_run_id(raw_run_id or f"{research_date.replace('-', '')}_{now.strftime('%H%M%S')}_{uuid4().hex[:6]}")
    title = _first_text(payload.get("title"), payload.get("subject"), f"A股盘前消息简报：{research_date}")
    if "�" in title:
        title = f"A股盘前消息简报：{research_date}"
    markdown = _first_text(payload.get("markdown"), payload.get("content"), payload.get("body"), payload.get("text"))
    sections = payload.get("sections") if isinstance(payload.get("sections"), list) else []
    sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
    tags = payload.get("tags") if isinstance(payload.get("tags"), list) else []
    decision_cards = payload.get("decision_cards") if isinstance(payload.get("decision_cards"), list) else []
    evidence_table = payload.get("evidence_table") if isinstance(payload.get("evidence_table"), list) else []
    watchlist = payload.get("watchlist") if isinstance(payload.get("watchlist"), list) else []
    scenario_plan = payload.get("scenario_plan") if isinstance(payload.get("scenario_plan"), list) else []
    risk_calendar = payload.get("risk_calendar") if isinstance(payload.get("risk_calendar"), list) else []
    data_gaps = payload.get("data_gaps") if isinstance(payload.get("data_gaps"), list) else []
    institutional_research = payload.get("institutional_research") if isinstance(payload.get("institutional_research"), list) else []
    schema_version = _ai_research_schema_version(payload.get("schema_version"))
    beginner_decision = None
    if schema_version == AI_RESEARCH_SCHEMA_VERSION:
        beginner_decision = _normalize_ai_research_beginner_decision(payload.get("beginner_decision"))
    summary = _first_text(payload.get("summary"), payload.get("abstract"), _markdown_summary(markdown), title)
    return {
        "run_id": run_id,
        "request_id": request_id,
        "received_at": received_at,
        "source_ip": source_ip,
        "source": _short_text(_first_text(payload.get("source"), headers.get("x-webhook-source"), "automation"), 80),
        "event_type": _short_text(_first_text(payload.get("event_type"), payload.get("type"), "ai_research.report"), 80),
        "research_date": _short_text(research_date, 32),
        "title": _short_text(title, 160),
        "summary": _short_text(summary, 500),
        "markdown": markdown,
        "sections": sections[:40],
        "sources": sources[:80],
        "tags": [str(item)[:40] for item in tags[:20]],
        "decision_cards": decision_cards[:12],
        "evidence_table": evidence_table[:30],
        "watchlist": watchlist[:30],
        "scenario_plan": scenario_plan[:12],
        "risk_calendar": risk_calendar[:30],
        "data_gaps": [str(item)[:300] for item in data_gaps[:30]],
        "institutional_research": institutional_research[:20],
        "schema_version": schema_version,
        "beginner_decision": beginner_decision,
        "payload": payload,
        "headers": _safe_webhook_headers(headers),
    }


def _contains_suspected_encoding_damage(value: object) -> bool:
    if isinstance(value, str):
        return "�" in value or re.search(r"\?{2,}", value) is not None
    if isinstance(value, dict):
        return any(_contains_suspected_encoding_damage(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_suspected_encoding_damage(item) for item in value)
    return False


def _ai_research_public_report(report: dict) -> dict:
    return {
        "run_id": str(report.get("run_id") or ""),
        "request_id": str(report.get("request_id") or ""),
        "received_at": str(report.get("received_at") or ""),
        "source_ip": str(report.get("source_ip") or ""),
        "source": str(report.get("source") or "automation"),
        "event_type": str(report.get("event_type") or "ai_research.report"),
        "research_date": str(report.get("research_date") or ""),
        "title": str(report.get("title") or "AI研报"),
        "summary": str(report.get("summary") or ""),
        "markdown": str(report.get("markdown") or ""),
        "sections": report.get("sections") if isinstance(report.get("sections"), list) else [],
        "sources": report.get("sources") if isinstance(report.get("sources"), list) else [],
        "tags": report.get("tags") if isinstance(report.get("tags"), list) else [],
        "decision_cards": report.get("decision_cards") if isinstance(report.get("decision_cards"), list) else [],
        "evidence_table": report.get("evidence_table") if isinstance(report.get("evidence_table"), list) else [],
        "watchlist": report.get("watchlist") if isinstance(report.get("watchlist"), list) else [],
        "scenario_plan": report.get("scenario_plan") if isinstance(report.get("scenario_plan"), list) else [],
        "risk_calendar": report.get("risk_calendar") if isinstance(report.get("risk_calendar"), list) else [],
        "data_gaps": report.get("data_gaps") if isinstance(report.get("data_gaps"), list) else [],
        "institutional_research": report.get("institutional_research") if isinstance(report.get("institutional_research"), list) else [],
        "schema_version": _ai_research_schema_version(report.get("schema_version")),
        "beginner_decision": report.get("beginner_decision") if isinstance(report.get("beginner_decision"), dict) else None,
    }


def _ai_research_schema_version(value: object) -> int:
    if isinstance(value, bool):
        raise AIResearchPayloadError("AI research schema_version must be 1 or 2")
    if value in (None, "", 1, "1"):
        return 1
    if value in (AI_RESEARCH_SCHEMA_VERSION, str(AI_RESEARCH_SCHEMA_VERSION)):
        return AI_RESEARCH_SCHEMA_VERSION
    raise AIResearchPayloadError("AI research schema_version must be 1 or 2")


def _normalize_ai_research_beginner_decision(value: object) -> dict:
    if not isinstance(value, dict):
        raise AIResearchPayloadError("schema_version 2 requires beginner_decision")

    stance = str(value.get("stance") or "").strip()
    if stance not in AI_RESEARCH_BEGINNER_STANCES:
        raise AIResearchPayloadError("beginner_decision.stance is invalid")
    headline = _required_beginner_text(value.get("headline"), "beginner_decision.headline", limit=160)
    primary_focus = _normalize_beginner_focus(value.get("primary_focus"), "primary_focus", allow_none=True)
    backup_focus = _normalize_beginner_focus(value.get("backup_focus"), "backup_focus", allow_none=True, condition_key="condition")
    if stance != "stand_aside" and primary_focus is None:
        raise AIResearchPayloadError("beginner_decision.primary_focus is required unless stance is stand_aside")

    continue_conditions = _normalize_beginner_conditions(
        value.get("continue_conditions"),
        "continue_conditions",
        allow_empty=stance == "stand_aside",
    )
    stop_conditions = _normalize_beginner_conditions(value.get("stop_conditions"), "stop_conditions")
    timeline = _normalize_beginner_timeline(value.get("timeline"))
    avoid_actions = _normalize_beginner_text_list(value.get("avoid_actions"), "avoid_actions", minimum=1, maximum=5)
    term_explanations = _normalize_beginner_term_explanations(value.get("term_explanations"))

    normalized = {
        "stance": stance,
        "headline": headline,
        "primary_focus": primary_focus,
        "continue_conditions": continue_conditions,
        "stop_conditions": stop_conditions,
        "timeline": timeline,
        "backup_focus": backup_focus,
        "avoid_actions": avoid_actions,
        "term_explanations": term_explanations,
    }
    _validate_beginner_visible_language(normalized)
    return normalized


def _normalize_beginner_focus(
    value: object,
    field: str,
    *,
    allow_none: bool,
    condition_key: str = "reason",
) -> dict | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, dict):
        raise AIResearchPayloadError(f"beginner_decision.{field} must be an object or null")
    return {
        "name": _required_beginner_text(value.get("name"), f"beginner_decision.{field}.name", limit=80),
        condition_key: _required_beginner_text(
            value.get(condition_key), f"beginner_decision.{field}.{condition_key}", limit=240
        ),
    }


def _normalize_beginner_conditions(value: object, field: str, *, allow_empty: bool = False) -> list[dict]:
    minimum = 0 if allow_empty else 1
    if not isinstance(value, list) or not minimum <= len(value) <= 4:
        raise AIResearchPayloadError(f"beginner_decision.{field} must contain {minimum}-4 items")
    result = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise AIResearchPayloadError(f"beginner_decision.{field}[{index}] must be an object")
        result.append({
            "time": _required_beginner_text(item.get("time"), f"beginner_decision.{field}[{index}].time", limit=20),
            "observation": _required_beginner_text(item.get("observation"), f"beginner_decision.{field}[{index}].observation", limit=240),
            "action": _required_beginner_text(item.get("action"), f"beginner_decision.{field}[{index}].action", limit=160),
        })
    return result


def _normalize_beginner_timeline(value: object) -> list[dict]:
    if not isinstance(value, list) or len(value) != len(AI_RESEARCH_BEGINNER_TIMES):
        raise AIResearchPayloadError("beginner_decision.timeline must contain 09:25, 09:35 and 10:30")
    result = []
    for index, (item, expected_time) in enumerate(zip(value, AI_RESEARCH_BEGINNER_TIMES)):
        if not isinstance(item, dict) or str(item.get("time") or "").strip() != expected_time:
            raise AIResearchPayloadError("beginner_decision.timeline must be ordered as 09:25, 09:35 and 10:30")
        result.append({
            "time": expected_time,
            "observation": _required_beginner_text(item.get("observation"), f"beginner_decision.timeline[{index}].observation", limit=240),
            "action": _required_beginner_text(item.get("action"), f"beginner_decision.timeline[{index}].action", limit=160),
            "if_unmet": _required_beginner_text(item.get("if_unmet"), f"beginner_decision.timeline[{index}].if_unmet", limit=160),
        })
    return result


def _normalize_beginner_text_list(value: object, field: str, *, minimum: int, maximum: int) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise AIResearchPayloadError(f"beginner_decision.{field} must contain {minimum}-{maximum} items")
    return [_required_beginner_text(item, f"beginner_decision.{field}[{index}]", limit=160) for index, item in enumerate(value)]


def _normalize_beginner_term_explanations(value: object) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 12:
        raise AIResearchPayloadError("beginner_decision.term_explanations must contain at most 12 items")
    result = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise AIResearchPayloadError(f"beginner_decision.term_explanations[{index}] must be an object")
        result.append({
            "term": _required_beginner_text(item.get("term"), f"beginner_decision.term_explanations[{index}].term", limit=40),
            "plain": _required_beginner_text(item.get("plain"), f"beginner_decision.term_explanations[{index}].plain", limit=240),
        })
    return result


def _required_beginner_text(value: object, field: str, *, limit: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise AIResearchPayloadError(f"{field} is required")
    if len(text) > limit:
        raise AIResearchPayloadError(f"{field} must not exceed {limit} characters")
    return text


def _validate_beginner_visible_language(decision: dict) -> None:
    visible = dict(decision)
    visible.pop("term_explanations", None)
    serialized = json.dumps(visible, ensure_ascii=False)
    for term in AI_RESEARCH_BEGINNER_FORBIDDEN_TERMS:
        if term in serialized:
            raise AIResearchPayloadError(f"beginner_decision primary content contains professional term: {term}")
    for phrase in AI_RESEARCH_BEGINNER_FORBIDDEN_ADVICE:
        if phrase in serialized:
            raise AIResearchPayloadError(f"beginner_decision contains prohibited investment instruction: {phrase}")
    for phrase in MARKET_DAY_BEGINNER_FORBIDDEN_SCORE_PHRASES:
        if phrase in serialized:
            raise AIResearchPayloadError(f"beginner_decision contains prohibited score implication: {phrase}")
    for pattern in MARKET_DAY_BEGINNER_SCORE_REGEXES:
        match = pattern.search(serialized)
        if match:
            raise AIResearchPayloadError(
                f"beginner_decision contains prohibited score implication: {match.group(0)}"
            )
    code_match = MARKET_DAY_BEGINNER_STOCK_CODE_RE.search(serialized)
    if code_match:
        raise AIResearchPayloadError(
            f"beginner_decision contains prohibited stock code: {code_match.group(0)}"
        )
    stock_name = _prohibited_beginner_stock_name(serialized)
    if stock_name:
        raise AIResearchPayloadError(f"beginner_decision contains prohibited stock name: {stock_name}")


def _safe_run_id(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "").strip()).strip(".-")
    return text[:96] or uuid4().hex


def _markdown_summary(markdown: str) -> str:
    text = re.sub(r"```.*?```", " ", str(markdown or ""), flags=re.S)
    text = re.sub(r"#+\s*", "", text)
    text = re.sub(r"[*_>`-]+", " ", text)
    return _short_text(text, 240)


def _auction_strength_report_from_payload(*, payload: dict, source_ip: str, request_id: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("auction strength payload must be a JSON object")
    trade_date = str(payload.get("trade_date") or "").strip()
    analysis_time = str(payload.get("analysis_time") or "").strip()
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    conclusion = payload.get("global_conclusion") if isinstance(payload.get("global_conclusion"), dict) else {}
    strong_stocks = _auction_stock_items(payload.get("top5_strong_stocks"), mode="strong")
    avoid_stocks = _auction_stock_items(payload.get("top5_avoid_stocks"), mode="avoid")
    report = {
        "id": uuid4().hex,
        "request_id": request_id,
        "received_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "source_ip": source_ip,
        "trade_date": trade_date,
        "analysis_time": analysis_time,
        "summary": {
            "one_sentence": _short_text(summary.get("one_sentence") if isinstance(summary, dict) else "", 500),
            "selection_logic": _short_text(summary.get("selection_logic") if isinstance(summary, dict) else "", 800),
            "data_limit": _short_text(summary.get("data_limit") if isinstance(summary, dict) else "", 800),
        },
        "top5_strong_stocks": strong_stocks,
        "top5_avoid_stocks": avoid_stocks,
        "global_conclusion": {
            "strongest_stock_at_925": _short_text(conclusion.get("strongest_stock_at_925") if isinstance(conclusion, dict) else "", 80),
            "strongest_theme_cluster": _short_text(conclusion.get("strongest_theme_cluster") if isinstance(conclusion, dict) else "", 120),
            "most_over_expected_stock": _short_text(conclusion.get("most_over_expected_stock") if isinstance(conclusion, dict) else "", 80),
            "best_capacity_confirmation": _short_text(conclusion.get("best_capacity_confirmation") if isinstance(conclusion, dict) else "", 80),
            "biggest_negative_feedback": _short_text(conclusion.get("biggest_negative_feedback") if isinstance(conclusion, dict) else "", 80),
            "one_sentence_for_930": _short_text(conclusion.get("one_sentence_for_930") if isinstance(conclusion, dict) else "", 500),
        },
        "raw_payload": payload,
    }
    report["global_conclusion"]["limit_open_emotion_anchors"] = _safe_auction_list(
        conclusion.get("limit_open_emotion_anchors") if isinstance(conclusion, dict) else [],
        limit=30,
    )
    report.update(
        {
            "theme_gate_result": _safe_auction_json(payload.get("theme_gate_result"), limit=100),
            "emotion_anchors": _safe_auction_list(payload.get("emotion_anchors"), limit=30),
            "timings": _auction_timings(payload),
            "quote_provider": _short_text(payload.get("quote_provider"), 80),
            "source_csv": _short_text(payload.get("source_csv"), 300),
            "data_limit": _safe_text_list(payload.get("data_limit"), limit=30, item_limit=300),
            "warnings": _safe_auction_warnings(payload.get("warnings")),
        }
    )
    return report


def _auction_strength_report_is_complete(report: dict) -> bool:
    strong_stocks = report.get("top5_strong_stocks")
    conclusion = report.get("global_conclusion")
    stock_fields = ("name", "code", "theme", "today_open_change", "reason", "observe_after_930")
    conclusion_fields = (
        "strongest_stock_at_925",
        "strongest_theme_cluster",
        "most_over_expected_stock",
        "biggest_negative_feedback",
        "one_sentence_for_930",
    )
    # Capacity confirmation is optional when auction turnover is unavailable.
    # An honest unknown must not silently suppress otherwise complete reports.
    conclusion_complete = isinstance(conclusion, dict) and all(
        str(conclusion.get(field) or "").strip() for field in conclusion_fields
    )
    stocks_complete = isinstance(strong_stocks, list) and len(strong_stocks) == 5
    if stocks_complete:
        for stock in strong_stocks:
            if not isinstance(stock, dict):
                stocks_complete = False
                break
            try:
                rank = int(stock.get("rank"))
            except (TypeError, ValueError):
                stocks_complete = False
                break
            if rank <= 0 or any(not str(stock.get(field) or "").strip() for field in stock_fields):
                stocks_complete = False
                break
    return bool(
        stocks_complete
        and conclusion_complete
    )


def _auction_stock_items(value: object, *, mode: str) -> list[dict]:
    if not isinstance(value, list):
        return []
    items: list[dict] = []
    for index, raw_item in enumerate(value[:20], start=1):
        if not isinstance(raw_item, dict):
            continue
        follow_key = "observe_after_930" if mode == "strong" else "risk_after_930"
        label_value = raw_item.get("label") or raw_item.get("role")
        if mode == "avoid":
            label_value = label_value or raw_item.get("risk_type")
        items.append(
            {
                "rank": _safe_rank(raw_item.get("rank"), fallback=index),
                "code": _short_text(raw_item.get("code"), 16),
                "name": _short_text(raw_item.get("name"), 80),
                "theme": _short_text(raw_item.get("theme"), 120),
                "today_open_price": _auction_number(raw_item.get("today_open_price")),
                "today_open_change": _short_text(raw_item.get("today_open_change") if raw_item.get("today_open_change") not in {None, ""} else raw_item.get("today_open_change_pct"), 40),
                "label": _short_text(label_value, 80),
                "theme_level": _short_text(raw_item.get("theme_level") or raw_item.get("expectation_status"), 120),
                "reason": _short_text(raw_item.get("reason"), 800),
                follow_key: _short_text(raw_item.get(follow_key), 800),
            }
        )
    items.sort(key=lambda item: item["rank"])
    return items


def _safe_rank(value: object, *, fallback: int) -> int:
    try:
        rank = int(value)
    except Exception:
        return fallback
    return rank if rank > 0 else fallback


def _safe_text_list(value: object, *, limit: int, item_limit: int) -> list[str]:
    if isinstance(value, list):
        raw_items = value
    elif value is None or value == "":
        raw_items = []
    else:
        raw_items = [value]
    items: list[str] = []
    for item in raw_items[:limit]:
        text = _short_text(item, item_limit)
        if text:
            items.append(text)
    return items


def _safe_auction_warnings(value: object) -> list[str]:
    blocked = ("不要输出", "提示词", "prompt", "system message", "developer message")
    return [
        item
        for item in _safe_text_list(value, limit=20, item_limit=300)
        if not any(token.lower() in item.lower() for token in blocked)
    ]


def _safe_auction_list(value: object, *, limit: int) -> list[object]:
    if not isinstance(value, list):
        return []
    return [_safe_auction_json(item, limit=limit) for item in value[:limit]]


def _safe_auction_json(value: object, *, limit: int = 50) -> object:
    if isinstance(value, dict):
        return {str(key): _safe_auction_json(item, limit=limit) for key, item in list(value.items())[:limit]}
    if isinstance(value, list):
        return [_safe_auction_json(item, limit=limit) for item in value[:limit]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _short_text(value, 500)


def _auction_number(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return round(float(value), 3)
    except Exception:
        return None


def _auction_timings(payload: dict) -> dict:
    source = payload.get("timings") if isinstance(payload.get("timings"), dict) else {}
    keys = [
        "prearm_elapsed_seconds",
        "quote_fetch_elapsed_seconds",
        "theme_summary_elapsed_seconds",
        "theme_judge_elapsed_seconds",
        "stock_pool_elapsed_seconds",
        "stock_judge_elapsed_seconds",
        "push_elapsed_seconds",
        "total_elapsed_seconds",
        "post_auction_elapsed_seconds",
    ]
    timings = {}
    for key in keys:
        number = _auction_number(source.get(key) if isinstance(source, dict) and key in source else payload.get(key))
        if number is not None:
            timings[key] = number
    return timings


def _recent_auction_strength_reports(path: Path, *, limit: int = 20, trade_date: str = "") -> list[dict]:
    if not path.exists():
        return []
    reports: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            report = json.loads(line)
        except Exception:
            continue
        if isinstance(report, dict):
            public_report = _auction_strength_public_report(report)
            if trade_date and public_report.get("trade_date") != trade_date:
                continue
            reports.append(public_report)
        if len(reports) >= limit:
            break
    return reports


def _auction_strength_report_count(path: Path, *, trade_date: str = "") -> int:
    if not path.exists():
        return 0
    total = 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return 0
    for line in lines:
        if not line.strip():
            continue
        try:
            report = json.loads(line)
        except Exception:
            continue
        if not isinstance(report, dict):
            continue
        if trade_date and str(report.get("trade_date") or "").strip() != trade_date:
            continue
        total += 1
    return total


def _is_today_trade_date(trade_date: str) -> bool:
    return str(trade_date or "").strip() == datetime.now(CN_TZ).date().isoformat()


def _market_breadth_access_payload(*, user: dict, billing_date: str) -> dict:
    related_id = f"market-breadth:{billing_date}"
    if str(user.get("role") or "") == "admin":
        billing_status = "admin_free"
    elif bool(user.get("membership_active")):
        billing_status = "membership_free"
    elif has_feature_access(
        AUTH_DB,
        user_id=int(user["id"]),
        feature="market_breadth_view",
        related_id=related_id,
    ):
        billing_status = "charged"
    else:
        billing_status = "pending_view"
    return {
        "billing_status": billing_status,
        "billing_cost": MARKET_BREADTH_BILLING_COST,
        "billing_date": billing_date,
        "user": user,
    }


def _fetch_market_breadth_state() -> dict:
    try:
        response = requests.get(f"{MARKET_BREADTH_INTERNAL_URL}/api/state", timeout=(2, 8))
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise AuthError("市场实时数据暂不可用，请稍后重试；本次不会扣除使用次数", 503) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("snap"), dict) or not payload["snap"]:
        raise AuthError("市场实时数据仍在准备中，请稍后重试；本次不会扣除使用次数", 503)
    return payload


def _auction_strength_public_report(report: dict) -> dict:
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    conclusion = report.get("global_conclusion") if isinstance(report.get("global_conclusion"), dict) else {}
    raw_payload = report.get("raw_payload") if isinstance(report.get("raw_payload"), dict) else {}
    public_report = {
        "id": str(report.get("id") or ""),
        "request_id": str(report.get("request_id") or ""),
        "received_at": str(report.get("received_at") or ""),
        "source_ip": str(report.get("source_ip") or ""),
        "trade_date": str(report.get("trade_date") or ""),
        "analysis_time": str(report.get("analysis_time") or ""),
        "summary": {
            "one_sentence": str(summary.get("one_sentence") or ""),
            "selection_logic": str(summary.get("selection_logic") or ""),
            "data_limit": str(summary.get("data_limit") or ""),
        },
        "top5_strong_stocks": _public_auction_stock_items(
            report.get("top5_strong_stocks"),
            follow_key="observe_after_930",
            raw_value=raw_payload.get("top5_strong_stocks"),
        ),
        "top5_avoid_stocks": _public_auction_stock_items(
            report.get("top5_avoid_stocks"),
            follow_key="risk_after_930",
            raw_value=raw_payload.get("top5_avoid_stocks"),
        ),
        "global_conclusion": {
            "strongest_stock_at_925": str(conclusion.get("strongest_stock_at_925") or ""),
            "strongest_theme_cluster": str(conclusion.get("strongest_theme_cluster") or ""),
            "most_over_expected_stock": str(conclusion.get("most_over_expected_stock") or ""),
            "best_capacity_confirmation": str(conclusion.get("best_capacity_confirmation") or ""),
            "biggest_negative_feedback": str(conclusion.get("biggest_negative_feedback") or ""),
            "one_sentence_for_930": str(conclusion.get("one_sentence_for_930") or ""),
            "limit_open_emotion_anchors": conclusion.get("limit_open_emotion_anchors") if isinstance(conclusion.get("limit_open_emotion_anchors"), list) else [],
        },
        "raw_payload": report.get("raw_payload") if "raw_payload" in report else {},
    }
    public_report.update(
        {
            "theme_gate_result": report.get("theme_gate_result") if isinstance(report.get("theme_gate_result"), dict) else {},
            "emotion_anchors": report.get("emotion_anchors") if isinstance(report.get("emotion_anchors"), list) else [],
            "timings": report.get("timings") if isinstance(report.get("timings"), dict) else {},
            "quote_provider": str(report.get("quote_provider") or ""),
            "source_csv": str(report.get("source_csv") or ""),
            "data_limit": report.get("data_limit") if isinstance(report.get("data_limit"), list) else [],
            "warnings": report.get("warnings") if isinstance(report.get("warnings"), list) else [],
        }
    )
    return public_report


def _auction_strength_report_summary(report: dict) -> dict:
    return {
        "id": str(report.get("id") or report.get("request_id") or ""),
        "request_id": str(report.get("request_id") or ""),
        "trade_date": str(report.get("trade_date") or ""),
        "analysis_time": str(report.get("analysis_time") or ""),
    }


def _public_auction_stock_items(value: object, *, follow_key: str, raw_value: object = None) -> list[dict]:
    if not isinstance(value, list):
        return []
    raw_items = raw_value if isinstance(raw_value, list) else []
    raw_by_code = {
        str(item.get("code") or "").strip(): item
        for item in raw_items
        if isinstance(item, dict) and str(item.get("code") or "").strip()
    }
    items = []
    for raw_item in value:
        if not isinstance(raw_item, dict):
            continue
        source_item = raw_by_code.get(str(raw_item.get("code") or "").strip(), {})
        open_price = raw_item.get("today_open_price")
        if open_price in {None, ""} and isinstance(source_item, dict):
            open_price = source_item.get("today_open_price")
        items.append(
            {
                "rank": _safe_rank(raw_item.get("rank"), fallback=len(items) + 1),
                "code": str(raw_item.get("code") or ""),
                "name": str(raw_item.get("name") or ""),
                "theme": str(raw_item.get("theme") or ""),
                "today_open_price": _auction_number(open_price),
                "today_open_change": str(raw_item.get("today_open_change") or ""),
                "label": str(raw_item.get("label") or ""),
                "theme_level": str(raw_item.get("theme_level") or ""),
                "reason": str(raw_item.get("reason") or ""),
                follow_key: str(raw_item.get(follow_key) or ""),
            }
        )
    items.sort(key=lambda item: item["rank"])
    return items


def _assert_webhook_secret(*, expected: str, header_value: str, query: str) -> None:
    expected = expected.strip()
    if not expected:
        return
    query_secret = ""
    for part in query.split("&"):
        key, _, value = part.partition("=")
        if key in {"secret", "token"}:
            query_secret = unquote(value)
            break
    if header_value.strip() != expected and query_secret.strip() != expected:
        raise AuthError("webhook secret mismatch", status=401)


def _webhook_event_from_request(*, payload: object, headers: dict[str, str], source_ip: str, request_id: str) -> dict:
    received_at = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    normalized = _normalize_webhook_payload(payload, headers)
    return {
        "id": uuid4().hex,
        "request_id": request_id,
        "received_at": received_at,
        "source_ip": source_ip,
        "source": normalized["source"],
        "event_type": normalized["event_type"],
        "title": normalized["title"],
        "summary": normalized["summary"],
        "payload": payload,
        "headers": _safe_webhook_headers(headers),
    }


def _normalize_webhook_payload(payload: object, headers: dict[str, str]) -> dict[str, str]:
    data = payload if isinstance(payload, dict) else {}
    source = _first_text(
        data.get("source"),
        data.get("platform"),
        data.get("provider"),
        data.get("app"),
        headers.get("x-webhook-source"),
        headers.get("user-agent"),
        "unknown",
    )
    event_type = _first_text(
        data.get("event"),
        data.get("event_type"),
        data.get("type"),
        data.get("action"),
        headers.get("x-event-type"),
        "message",
    )
    title = _first_text(
        data.get("title"),
        data.get("name"),
        data.get("subject"),
        data.get("message"),
        data.get("text"),
        f"{source} / {event_type}",
    )
    summary = _first_text(
        data.get("summary"),
        data.get("description"),
        data.get("content"),
        data.get("message"),
        data.get("text"),
        _short_json(payload, 220),
    )
    return {
        "source": _short_text(source, 80),
        "event_type": _short_text(event_type, 80),
        "title": _short_text(title, 140),
        "summary": _short_text(summary, 260),
    }


def _append_webhook_event(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")


def _recent_webhook_events(path: Path, *, limit: int = 30) -> list[dict]:
    if not path.exists():
        return []
    events: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if isinstance(event, dict):
            events.append(_webhook_public_event(event))
        if len(events) >= limit:
            break
    return events


def _webhook_event_count(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    except Exception:
        return 0


def _webhook_public_event(event: dict) -> dict:
    return {
        "id": str(event.get("id") or ""),
        "request_id": str(event.get("request_id") or ""),
        "received_at": str(event.get("received_at") or ""),
        "source_ip": str(event.get("source_ip") or ""),
        "source": str(event.get("source") or "unknown"),
        "event_type": str(event.get("event_type") or "message"),
        "title": str(event.get("title") or "Webhook event"),
        "summary": str(event.get("summary") or ""),
        "payload": event.get("payload") if "payload" in event else {},
        "headers": event.get("headers") if isinstance(event.get("headers"), dict) else {},
    }


def _safe_webhook_headers(headers: dict[str, str]) -> dict[str, str]:
    blocked = {"authorization", "cookie", "x-webhook-secret", "x-ai-research-secret", "x-market-day-secret"}
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in blocked and not key.lower().startswith("x-forwarded")
    }


def _first_text(*values: object) -> str:
    for value in values:
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            text = _short_json(value, 160)
        else:
            text = str(value).strip()
        if text:
            return text
    return ""


def _short_json(value: object, limit: int) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        text = str(value)
    return _short_text(text, limit)


def _short_text(value: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _read_json_file(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _recent_report_title(run_dir: Path, first: dict) -> str:
    trade = _recent_report_trade_info(run_dir)
    if trade:
        name = trade.get("name") or trade.get("code") or "未知股票"
        side = _trade_side_label(trade.get("side"))
        trade_at = " ".join(part for part in [trade.get("trade_date"), trade.get("trade_time")] if part).strip()
        return " - ".join(part for part in [str(name), side, trade_at] if part)
    return str(first.get("title") or _report_title_from_stem(run_dir.name))


def _recent_report_trade_info(run_dir: Path) -> dict[str, str]:
    manual_path = run_dir / "manual_trade_source.json"
    if manual_path.exists():
        try:
            data = json.loads(manual_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        if isinstance(data, dict):
            return {str(key): str(value) for key, value in data.items() if value is not None}

    csv_path = run_dir / "ai_trades.csv"
    if csv_path.exists():
        try:
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                row = next(csv.DictReader(handle), None)
        except Exception:
            row = None
        if isinstance(row, dict):
            return {str(key): str(value) for key, value in row.items() if value is not None}
    return {}


def _trade_side_label(value: object) -> str:
    text = str(value or "").strip().lower()
    if text in {"sell", "s"} or "卖" in text:
        return "卖出"
    if text in {"buy", "b"} or "买" in text:
        return "买入"
    return text


def _event_payload(event, settings: VoiceSettings, errors: list[str]) -> dict:
    occurred_at = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    voice_name = settings.openai_voice if settings.provider == "openai" else settings.edge_voice
    message = event.message
    voice_line = event.plan.voice_line or event.message
    audio_url = ""
    response_id = ""
    try:
        narration = narrate_alert_event(event, WATCH_AUDIO_DIR, settings)
        message = str(narration.get("message") or message)
        voice_line = str(narration.get("voice_line") or voice_line)
        audio_url = _audio_url(narration.get("audio_path"))
        response_id = str(narration.get("agent_response_id") or "")
    except Exception as exc:
        errors.append(f"{event.plan.code}: 提醒语音生成失败 - {exc}")

    payload = {
        "key": event_dedupe_key(event),
        "plan_id": event.plan.plan_id,
        "code": event.plan.code,
        "name": event.plan.name,
        "level": event.level,
        "triggered_key": event.triggered_key,
        "message": message,
        "voice_line": voice_line,
        "voice_provider": settings.provider,
        "voice_name": voice_name,
        "occurred_at": occurred_at,
        "quote": asdict(event.quote),
        "agent_response_id": response_id,
    }
    if audio_url:
        payload["audio_url"] = audio_url
    return payload


def _audio_url(path: object) -> str:
    if not path:
        return ""
    filename = Path(str(path)).name
    return f"/api/watch/audio/{filename}" if filename else ""


def _notice_items_from_payload(payload: dict) -> list[str]:
    raw_items = payload.get("items")
    if isinstance(raw_items, list):
        return [str(item) for item in raw_items]
    text = str(payload.get("items_text") or payload.get("content") or "")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _publish_email_options(payload: dict) -> tuple[bool, str]:
    if "send_email" not in payload or type(payload["send_email"]) is not bool:
        raise AuthError("发布公告时必须明确选择是否发送邮件", 400)
    request_id = str(payload.get("request_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", request_id):
        raise AuthError("发布公告 request_id 无效", 400)
    return payload["send_email"], request_id


def _optional_float(value: object) -> float | None:
    if value in {None, ""}:
        return None
    try:
        number = float(value)
    except Exception:
        raise ValueError("买入价必须是数字")
    if number <= 0:
        raise ValueError("买入价必须大于 0")
    return number


def _load_seen_event_map(path: str | Path) -> dict[str, str]:
    file_path = Path(path)
    if not file_path.exists():
        return {}
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if isinstance(data, dict):
        return {str(key): str(value) for key, value in data.items()}
    if isinstance(data, list):
        return {str(item): "" for item in data}
    return {}


def _save_seen_event_map(path: str | Path, values: dict[str, str]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    while len(values) > MAX_SEEN_EVENTS:
        values.pop(next(iter(values)))
    file_path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")


def _assert_port_available(host: str, port: int) -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind((host, port))
    except OSError as exc:
        raise RuntimeError(f"Backend port {host}:{port} is already in use; stop the old trade_review_agent.api.simple_api process first") from exc
    finally:
        probe.close()


def _run_auction_top1_refresh_once() -> None:
    appended = refresh_top1_performance(
        auction_reports_path=AUCTION_STRENGTH_PATH,
        performance_path=AUCTION_TOP1_PERFORMANCE_PATH,
        cache_db=CACHE_DB,
    )
    _write_api_event(
        "auction_top1_performance_refresh",
        {
            "appended_count": len(appended),
            "auction_reports_path": str(AUCTION_STRENGTH_PATH),
            "performance_path": str(AUCTION_TOP1_PERFORMANCE_PATH),
        },
    )


def _auction_top1_refresh_clock() -> None:
    while True:
        next_run = auction_top1_next_refresh_at(datetime.now(CN_TZ))
        seconds = max((next_run - datetime.now(CN_TZ)).total_seconds(), 1)
        time.sleep(seconds)
        try:
            _run_auction_top1_refresh_once()
        except Exception as exc:
            _write_api_error(
                request_id="auction-top1-clock",
                method="SCHEDULER",
                path="/api/auction-strength/performance",
                run_id="",
                stage="daily_auction_top1_refresh",
                exc=exc,
                recovered=True,
            )


def _start_auction_top1_refresh_clock() -> None:
    if os.getenv("DISABLE_AUCTION_TOP1_CLOCK", "").strip().lower() in {"1", "true", "yes", "on"}:
        return
    thread = threading.Thread(target=_auction_top1_refresh_clock, name="auction-top1-refresh-clock", daemon=True)
    thread.start()


def _update_email_queue_worker(worker_index: int) -> None:
    smtp_session = UpdateEmailSMTPSession()
    try:
        while True:
            UPDATE_EMAIL_QUEUE_WAKE.wait(timeout=5)
            UPDATE_EMAIL_QUEUE_WAKE.clear()
            try:
                while True:
                    processed_update = process_next_update_email(
                        AUTH_DB, sender=smtp_session.send_update_notice
                    )
                    processed_top5 = process_next_daily_top5_email(
                        AUTH_DB, smtp_session=smtp_session
                    )
                    processed_top5_close = process_next_daily_top5_close_email(
                        AUTH_DB, cache_db=CACHE_DB, smtp_session=smtp_session
                    )
                    processed_market_day = process_next_ai_report_email(
                        AUTH_DB, report_type="market_day", smtp_session=smtp_session
                    )
                    processed_ai_research = process_next_ai_report_email(
                        AUTH_DB, report_type="ai_research", smtp_session=smtp_session
                    )
                    if not any((processed_update, processed_top5, processed_top5_close, processed_market_day, processed_ai_research)):
                        break
            except Exception as exc:
                _write_api_error(
                    request_id=f"update-email-worker-{worker_index}",
                    method="WORKER",
                    path="/api/admin/update-email-campaigns",
                    run_id="",
                    stage="update_email_queue",
                    exc=exc,
                    recovered=True,
                )
    finally:
        smtp_session.close()


def _start_update_email_queue_worker() -> None:
    recover_update_email_queue(AUTH_DB)
    recover_daily_top5_email_queue(AUTH_DB)
    recover_daily_top5_close_email_queue(AUTH_DB)
    recover_ai_report_email_queue(AUTH_DB)
    for worker_index in range(_configured_update_email_worker_count()):
        thread = threading.Thread(
            target=_update_email_queue_worker,
            args=(worker_index + 1,),
            name=f"update-email-queue-{worker_index + 1}",
            daemon=True,
        )
        thread.start()


def _bounce_imap_worker() -> None:
    while True:
        try:
            process_bounce_imap_inbox(AUTH_DB)
        except Exception as exc:
            _write_api_error(
                request_id="bounce-imap-worker",
                method="WORKER",
                path="/workers/bounce-imap",
                run_id="",
                stage="bounce_imap_inbox",
                exc=exc,
                recovered=True,
            )
        time.sleep(60)


def _start_bounce_imap_worker() -> None:
    if os.getenv("BOUNCE_IMAP_ENABLED", "").strip().lower() not in {"1", "true", "yes", "on"}:
        return
    thread = threading.Thread(
        target=_bounce_imap_worker,
        name="bounce-imap-worker",
        daemon=True,
    )
    thread.start()


def _configured_update_email_worker_count() -> int:
    raw = os.getenv("UPDATE_EMAIL_WORKER_COUNT", str(UPDATE_EMAIL_WORKER_COUNT)).strip()
    try:
        configured = int(raw)
    except ValueError:
        configured = UPDATE_EMAIL_WORKER_COUNT
    return max(1, min(configured, 16))


def run(host: str = "0.0.0.0", port: int = 8600) -> None:
    load_env(BASE_DIR / ".env")
    _assert_port_available(host, port)
    init_auth_db(AUTH_DB)
    init_stock_research_schema(AUTH_DB)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    MARKET_DAY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    AI_RESEARCH_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    _prune_market_day_reports()
    _prune_ai_research_reports()
    WATCH_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    _start_auction_top1_refresh_clock()
    _start_update_email_queue_worker()
    _start_bounce_imap_worker()
    recover_stock_research_jobs(AUTH_DB)
    server = SingleInstanceThreadingHTTPServer((host, port), TradeReviewHandler)
    print(f"Trade Review API listening on http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    run()
