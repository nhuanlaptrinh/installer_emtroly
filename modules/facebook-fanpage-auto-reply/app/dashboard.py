# -*- coding: utf-8 -*-
"""Local Web Dashboard (127.0.0.1) with 1-click Facebook Login, Fanpage Picker & Auto-Reply."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hmac
import http.server
import json
import secrets
import threading
import urllib.parse
from pathlib import Path
from typing import Any

from . import APP_VERSION
from .config import AppConfig, parse_env_file, update_env_file
from .database import FanpageDatabase
from .doc_importer import extract_document_to_markdown
from .engine import FanpageEngine
from .graph_api import MetaGraphClient
from .knowledge import (
    ROLE_PRESETS,
    delete_knowledge_file,
    ensure_default_knowledge,
    list_knowledge_files,
    read_knowledge_file,
    resolve_role_preset,
    save_knowledge_file,
    save_page_profile,
)
from .reporter import current_local_dt, generate_daily_report
from .sheet_sync import fetch_remote_knowledge
from .worker_manager import ensure_worker_running, get_worker_status, stop_worker


OAUTH_RELAY_URL = "https://workanhlaptrinh123.github.io/openclaw-video-factory/oauth-callback.html"
OAUTH_RELAY_LOCAL_PORT = 18765
FACEBOOK_OAUTH_SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_engagement",
    "pages_messaging",
    "pages_manage_metadata",
]


DASHBOARD_HTML = """<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Chăm Sóc Fanpage AI — Em Trợ Lý</title>
  <style>
    :root {
      --bg: #f8fafc; --card: #ffffff; --border: #e2e8f0;
      --text: #0f172a; --muted: #64748b; --blue: #2563eb;
      --blue-soft: #eff6ff; --green: #059669; --green-soft: #ecfdf5;
      --amber: #b45309; --amber-soft: #fffbeb; --red: #dc2626; --red-soft: #fef2f2;
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: "Segoe UI", system-ui, sans-serif; background: var(--bg); color: var(--text); }
    .topbar { background: #fff; border-bottom: 1px solid var(--border); padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
    .brand { font-size: 17px; font-weight: 700; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .pill { font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border); background: #fff; }
    .pill.ok { color: var(--green); background: var(--green-soft); border-color: #a7f3d0; }
    .pill.warn { color: var(--amber); background: var(--amber-soft); border-color: #fde68a; }
    .pill.danger { color: var(--red); background: var(--red-soft); border-color: #fecaca; }
    .wrap { max-width: 1120px; margin: 18px auto; padding: 0 18px 40px; }
    .tabs { display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; }
    .tab { border: 1px solid var(--border); background: #fff; padding: 8px 14px; border-radius: 8px; cursor: pointer; font-weight: 600; color: var(--muted); }
    .tab.active { background: var(--blue); color: #fff; border-color: var(--blue); }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 14px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 14px; }
    .connect-card { border: 1.5px solid #93c5fd; background: linear-gradient(180deg, #eff6ff 0%, #ffffff 68%); }
    .page-item { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; background: #fff; border: 1px solid #a7f3d0; border-radius: 10px; padding: 12px 14px; margin-top: 8px; }
    .kpi-label { font-size: 12px; color: var(--muted); margin-bottom: 6px; }
    .kpi-val { font-size: 24px; font-weight: 700; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
    button, a.btn { display: inline-block; text-decoration: none; border: 1px solid var(--border); background: #fff; color: var(--text); padding: 8px 13px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 13px; }
    button.primary, a.btn.primary { background: var(--blue); color: #fff; border-color: var(--blue); }
    button.hero-fb { background: #1877f2; color: #fff; border-color: #1877f2; padding: 11px 18px; font-size: 14px; border-radius: 10px; }
    button.success { background: var(--green); color: #fff; border-color: var(--green); }
    button.soft, a.btn.soft { background: var(--blue-soft); color: var(--blue); border-color: #bfdbfe; }
    button.danger { background: var(--red-soft); color: var(--red); border-color: #fecaca; }
    input, textarea, select { width: 100%; padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 8px; font-family: inherit; font-size: 13px; }
    textarea { min-height: 180px; resize: vertical; }
    label { display: block; font-size: 12px; font-weight: 600; color: #334155; margin: 10px 0 4px; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid #f1f5f9; vertical-align: top; }
    th { color: var(--muted); font-size: 12px; }
    .hidden { display: none !important; }
    .muted { color: var(--muted); font-size: 12px; }
    .toast { position: fixed; bottom: 18px; right: 18px; background: #0f172a; color: #fff; padding: 10px 14px; border-radius: 8px; font-size: 13px; display: none; max-width: 440px; z-index: 50; }
    code { background: #f1f5f9; padding: 2px 6px; border-radius: 5px; font-size: 12px; }
    details summary { cursor: pointer; font-weight: 600; font-size: 13px; color: #1e3a8a; padding: 6px 0; }
  </style>
</head>
<body>
  <div class="topbar">
    <div class="brand">
      <span>Chăm Sóc Fanpage AI</span>
      <span id="pageBadge" class="pill warn">Chưa kết nối Fanpage</span>
      <span id="workerBadge" class="pill">Worker nền: —</span>
      <span id="runBadge" class="pill warn">Đang tạm dừng</span>
      <span id="modeBadge" class="pill warn">DRY-RUN</span>
    </div>
    <div class="row">
      <button class="soft" onclick="toggleConnectPanel()">Kết nối / Đổi Fanpage</button>
      <button class="soft" onclick="runAction('run-once')">Quét 1 lượt ngay</button>
      <button class="primary" onclick="runAction('report')">Xuất &amp; gửi báo cáo Telegram</button>
    </div>
  </div>

  <div class="wrap">
    <!-- 1-Click Facebook Login & Fanpage Picker Card -->
    <div id="connectCard" class="card connect-card">
      <div class="row" style="justify-content:space-between; margin-bottom:8px">
        <div>
          <h3 style="margin:0; color:#1e3a8a">Kết nối Fanpage cần chăm sóc &amp; trả lời tự động</h3>
          <div class="muted" style="margin-top:3px">Toàn bộ Token, lịch sử &amp; tiến trình AI chạy 100% cục bộ ngay trên máy tính của bạn — bạn hoàn toàn tự quản lý riêng.</div>
        </div>
        <button id="btnDisconnectPage" class="danger hidden" onclick="disconnectPage()">Ngắt kết nối Fanpage</button>
      </div>

      <!-- Auto-fetched Fanpage List -->
      <div id="pagePickerBox" class="card hidden" style="background:#ecfdf5; border-color:#6ee7b7; margin:10px 0">
        <strong style="color:#065f46; font-size:14px">✓ Đã lấy được danh sách Fanpage của bạn — Chọn Fanpage cần chăm sóc:</strong>
        <div id="pagePickerList"></div>
      </div>

      <!-- Primary 1-Box Token Connect (Cách 1 - Mặc định gọn nhất) -->
      <div style="margin: 10px 0 8px">
        <label style="margin-top:0; font-size:13px">Chỉ cần 1 ô duy nhất: Dán mã Token (<code>Generate Access Token</code>) của bạn</label>
        <div class="muted" style="margin-bottom:8px">
          Lấy tại <a href="https://developers.facebook.com/tools/explorer/" target="_blank" rel="noopener">Meta Graph API Explorer</a> hoặc System User (quyền <code>pages_show_list, pages_read_engagement, pages_manage_engagement, pages_messaging</code>) → dán chuỗi <code>EAA...</code> vào dưới đây (hệ thống tự nhận diện Fanpage của bạn):
        </div>
        <div class="row">
          <input id="quickTokenInput" type="password" placeholder="Dán mã META_ACCESS_TOKEN (EAA...) vào đây" style="flex:1; min-width:260px; height:38px" />
          <button class="primary" style="height:38px; padding:0 18px" onclick="connectQuickToken()">Kết nối &amp; Lấy Fanpage</button>
          <button id="btnOneClickFb" class="soft hidden" style="height:38px" onclick="oneClickFacebookLogin()">Hoặc Đăng nhập Facebook OAuth</button>
        </div>
      </div>

      <!-- Optional Advanced Self-Owned Meta App OAuth -->
      <details id="customAppDetails" style="margin-top:6px">
        <summary>＋ Thêm cấu hình nâng cao (không bắt buộc): Dùng Meta App OAuth riêng</summary>
        <div style="padding-top:8px">
          <div class="muted" style="margin-bottom:8px">
            Chỉ dùng khi bạn muốn đăng nhập qua Meta App riêng. Redirect URI cục bộ: <code id="localOAuthRedirectCode">http://localhost:8825/oauth/callback</code>
          </div>
          <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); margin-bottom:8px">
            <div><label style="margin-top:0">Meta App ID (tùy chọn)</label><input id="selfAppId" placeholder="VD: 123456789012345" /></div>
            <div><label style="margin-top:0">Meta App Secret (tùy chọn)</label><input id="selfAppSecret" type="password" placeholder="App Secret" /></div>
          </div>
          <button class="soft" onclick="startSelfOAuth()">Lưu App riêng &amp; Đăng nhập Facebook</button>
        </div>
      </details>
    </div>

    <div class="tabs">
      <button class="tab active" onclick="showTab('overview', this)">Tổng quan &amp; Điều khiển</button>
      <button class="tab" onclick="showTab('knowledge', this)">Kho tri thức AI</button>
      <button class="tab" onclick="showTab('pauses', this)">Hội thoại &amp; Nhường nhân viên</button>
      <button class="tab" onclick="showTab('reports', this)">Báo cáo &amp; Nhật ký</button>
    </div>

    <section id="tab-overview">
      <div class="grid">
        <div class="card"><div class="kpi-label">Bình luận hôm nay</div><div id="kpiComments" class="kpi-val">0</div></div>
        <div class="card"><div class="kpi-label">Inbox hôm nay</div><div id="kpiInbox" class="kpi-val">0</div></div>
        <div class="card"><div class="kpi-label">Đang nhường nhân viên</div><div id="kpiPauses" class="kpi-val">0</div></div>
        <div class="card"><div class="kpi-label">Lỗi gần nhất</div><div id="kpiFailed" class="kpi-val">0</div></div>
      </div>

      <div class="card">
        <h3 style="margin-top:0">Điều khiển hoạt động trên máy</h3>
        <div class="row" style="margin-bottom:12px">
          <button id="btnTogglePause" class="primary" onclick="toggleBool('PAUSED', !state.paused)">Bật tự động trả lời</button>
          <button id="btnToggleDry" class="soft" onclick="toggleBool('DRY_RUN', !state.dry_run)">Chuyển sang chế độ LIVE (trả lời thật)</button>
          <button id="btnWorkerCtl" class="soft" onclick="toggleWorker()">Khởi động lại Worker nền</button>
          <button class="soft" onclick="runAction('test-token')">Kiểm tra kết nối Fanpage</button>
        </div>
        <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));">
          <div>
            <label><input type="checkbox" id="chkComments" style="width:auto"> Tự trả lời Bình luận</label>
            <label><input type="checkbox" id="chkLikeComments" style="width:auto"> Tự bấm Like (👍) bình luận của khách</label>
            <label><input type="checkbox" id="chkInbox" style="width:auto"> Tự trả lời Inbox Messenger</label>
            <label><input type="checkbox" id="chkPrivateReply" style="width:auto"> Nhắn riêng (Private Reply) khi khách bình luận</label>
            <label><input type="checkbox" id="chkHidePhone" style="width:auto"> Tự ẩn bình luận chứa Số điện thoại</label>
            <label><input type="checkbox" id="chkHotLeadAlert" style="width:auto"> Báo nóng về Telegram ngay khi khách để lại SĐT</label>
            <label><input type="checkbox" id="chkReturningMemory" style="width:auto"> Trí nhớ Khách quen (nhớ chủ đề cũ &amp; không xin lại SĐT đã có)</label>
            <label><input type="checkbox" id="chkMoodGuard" style="width:auto"> Phanh cảm xúc (xin lỗi khéo, dừng AI &amp; báo gấp khi khách bức xúc)</label>
          </div>
          <div>
            <label><input type="checkbox" id="chkWebhook" style="width:auto"> Bật Local Webhook Server (dùng với Tunnel cá nhân)</label>
            <label>Webhook URL cục bộ</label>
            <input id="webhookLocalUrl" readonly />
            <label>Meta Verify Token</label>
            <input id="verifyTokenBox" readonly />
          </div>
        </div>
        <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); margin-top:8px">
          <div><label>Chu kỳ quét (giây)</label><input id="pollInterval" type="number" min="5" max="3600" /></div>
          <div><label>Tạm dừng khi nhân viên nhắn (phút)</label><input id="humanPauseMinutes" type="number" min="1" max="1440" /></div>
          <div><label>Giờ gửi báo cáo Telegram (HH:MM)</label><input id="reportTime" /></div>
          <div><label>Tên thương hiệu / Fanpage</label><input id="brandName" /></div>
        </div>
        <div class="grid" style="grid-template-columns: 260px 1fr; margin-top:8px">
          <div>
            <label>Chức năng / Vai trò riêng của Fanpage này</label>
            <select id="rolePresetSelect" onchange="applyRolePreset()">
              <option value="custom">Tùy chỉnh riêng theo Fanpage</option>
              <option value="education">Đào tạo &amp; Tư vấn khóa học</option>
              <option value="sales">Bán hàng &amp; Chốt đơn</option>
              <option value="booking">Đặt lịch Dịch vụ / Phòng khám / Spa</option>
              <option value="support">CSKH &amp; Hỗ trợ kỹ thuật</option>
            </select>
          </div>
          <div>
            <label>Prompt hệ thống (Vai trò, xưng hô &amp; quy trình của riêng Page này)</label>
            <textarea id="systemPrompt" style="min-height:90px"></textarea>
          </div>
        </div>
        <label>Tin nhắn dự phòng khi AI bận / lỗi</label>
        <input id="fallbackReply" />
        <label>Câu xin lỗi khéo khi khách bức xúc / khiếu nại (dùng <code>{name}</code> để tự chèn tên khách)</label>
        <input id="moodApologyReply" />
        <details style="margin-top:10px">
          <summary>Tùy chọn nâng cao: Dùng AI API Key riêng (bỏ trống sẽ tự dùng AI của Em Trợ Lý)</summary>
          <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); padding-top:6px">
            <div><label style="margin-top:0">AI API Key riêng</label><input id="customAiKey" type="password" placeholder="Để trống nếu dùng chung Em Trợ Lý" /></div>
            <div><label style="margin-top:0">AI Base URL riêng</label><input id="customAiBaseUrl" placeholder="VD: https://api.openai.com/v1" /></div>
            <div><label style="margin-top:0">Model AI</label><input id="customAiModel" placeholder="VD: gpt-4o-mini" /></div>
          </div>
        </details>
        <div style="margin-top:12px">
          <button class="primary" onclick="saveSettings()">Lưu cấu hình</button>
        </div>
      </div>
    </section>

    <section id="tab-knowledge" class="hidden">
      <div class="card" style="margin-bottom:14px">
        <div class="row" style="justify-content:space-between; flex-wrap:wrap; gap:8px">
          <div>
            <h3 style="margin:0">Kho tri thức riêng của Fanpage (Đồng bộ trực tiếp vào OpenClaw Workspace)</h3>
            <div class="muted" style="margin-top:4px">Nơi lưu thực tế trên máy: <code id="kbDirBadge">...</code></div>
          </div>
          <div class="row">
            <input type="file" id="kbUploadInput" multiple accept=".docx,.xlsx,.csv,.tsv,.pdf,.md,.txt,.json,.html" style="display:none" onchange="uploadKbFiles(this)" />
            <button class="primary" onclick="document.getElementById('kbUploadInput').click()">📤 Tải file lên (.docx, .xlsx, .csv, .pdf, .txt, .md)</button>
          </div>
        </div>
        <div class="row" style="margin-top:12px; gap:8px; flex-wrap:wrap">
          <input id="sheetSyncUrl" placeholder="Dán 1 Link Google Sheet hoặc Google Docs (chế độ 'Ai có link đều xem được' — không cần API Key)" style="flex:1; min-width:280px" />
          <button class="soft" onclick="syncGoogleSheet()">🔗 Đồng bộ Google Sheet / Docs ngay</button>
        </div>
      </div>
      <div class="card">
        <div class="row" style="justify-content:space-between; margin-bottom:10px">
          <h3 style="margin:0">Tệp tri thức đang có (.md / .txt)</h3>
          <div class="row">
            <input id="newKbName" placeholder="vd: 02_bang_gia.md" style="width:200px" />
            <button class="soft" onclick="createKb()">+ Tạo tệp mới</button>
          </div>
        </div>
        <div class="grid" style="grid-template-columns: 240px 1fr;">
          <div id="kbList" style="border-right:1px solid var(--border); padding-right:12px"></div>
          <div>
            <div class="row" style="justify-content:space-between; margin-bottom:6px">
              <strong id="kbActiveTitle">Chọn một tệp tri thức</strong>
              <div class="row">
                <button class="primary" onclick="saveKb()">Lưu tệp</button>
                <button class="danger" onclick="deleteKb()">Xóa tệp</button>
              </div>
            </div>
            <textarea id="kbContent" style="min-height:300px"></textarea>
          </div>
        </div>
      </div>
    </section>

    <section id="tab-pauses" class="hidden">
      <div class="card">
        <div class="row" style="justify-content:space-between">
          <h3 style="margin:0">Khách hàng đang tạm dừng AI (Nhân viên tiếp quản)</h3>
          <div class="row">
            <input id="manualPauseThread" placeholder="Thread / PSID" style="width:180px" />
            <button class="soft" onclick="pauseThread(true)">Tạm dừng vĩnh viễn</button>
          </div>
        </div>
        <table>
          <thead><tr><th>Thread</th><th>Khách (ẩn danh)</th><th>Lý do</th><th>Hết hạn</th><th>Thao tác</th></tr></thead>
          <tbody id="pauseRows"></tbody>
        </table>
      </div>
      <div class="card">
        <h3 style="margin-top:0">Lịch sử phản hồi gần đây</h3>
        <table>
          <thead><tr><th>Thời gian</th><th>Kênh</th><th>Khách</th><th>Nội dung khách</th><th>Phản hồi AI</th><th>Trạng thái</th></tr></thead>
          <tbody id="eventRows"></tbody>
        </table>
      </div>
    </section>

    <section id="tab-reports" class="hidden">
      <div class="card">
        <div class="row" style="justify-content:space-between">
          <h3 style="margin:0">Báo cáo hằng ngày</h3>
          <button class="primary" onclick="runAction('report')">Tạo &amp; gửi báo cáo hôm nay</button>
        </div>
        <table>
          <thead><tr><th>Ngày</th><th>Bình luận</th><th>Inbox</th><th>Nhân viên tiếp quản</th><th>Telegram</th><th>Tải xuống</th></tr></thead>
          <tbody id="reportRows"></tbody>
        </table>
      </div>
      <div class="card">
        <h3 style="margin-top:0">Nhật ký hoạt động</h3>
        <table>
          <thead><tr><th>Thời gian</th><th>Mức</th><th>Sự kiện</th><th>Chi tiết</th></tr></thead>
          <tbody id="logRows"></tbody>
        </table>
      </div>
    </section>
  </div>

  <div id="toast" class="toast"></div>

  <script>
    const CSRF_TOKEN = __CSRF_TOKEN_JSON__;
    let state = { paused: true, dry_run: true, oauth_ready: false, worker: { running: false } };
    let activeKb = "";
    let manualShowConnect = false;

    function toast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.style.display = "block";
      setTimeout(() => { el.style.display = "none"; }, 4200);
    }

    async function api(url, opts = {}) {
      const headers = Object.assign({}, opts.headers || {});
      if (opts.method && opts.method !== "GET") {
        headers["X-CSRF-Token"] = CSRF_TOKEN;
        headers["Content-Type"] = "application/json";
      }
      const res = await fetch(url, Object.assign({}, opts, { headers }));
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Lỗi API");
      return data;
    }

    function toggleConnectPanel() {
      const card = document.getElementById("connectCard");
      manualShowConnect = card.classList.contains("hidden");
      card.classList.toggle("hidden", !manualShowConnect);
    }

    function showTab(name, btn) {
      for (const sec of document.querySelectorAll("section[id^='tab-']")) sec.classList.add("hidden");
      for (const t of document.querySelectorAll(".tab")) t.classList.remove("active");
      document.getElementById("tab-" + name).classList.remove("hidden");
      btn.classList.add("active");
    }

    function renderCandidatePages(pages) {
      const box = document.getElementById("pagePickerBox");
      const listEl = document.getElementById("pagePickerList");
      if (!pages || !pages.length) {
        box.classList.add("hidden");
        return;
      }
      listEl.innerHTML = "";
      for (const p of pages) {
        const row = document.createElement("div");
        row.className = "page-item";
        const info = document.createElement("div");
        const title = document.createElement("strong");
        title.textContent = p.page_name;
        const sub = document.createElement("div");
        sub.className = "muted";
        sub.textContent = "Page ID: " + p.page_id;
        info.appendChild(title);
        info.appendChild(sub);

        const actions = document.createElement("div");
        actions.className = "row";

        const btnLive = document.createElement("button");
        btnLive.className = "success";
        btnLive.textContent = "Chọn & Bật trả lời tự động ngay";
        btnLive.onclick = () => selectAndActivatePage(p.page_id, "live");

        const btnDry = document.createElement("button");
        btnDry.className = "soft";
        btnDry.textContent = "Chọn & Chạy thử (Dry-Run)";
        btnDry.onclick = () => selectAndActivatePage(p.page_id, "dry_run");

        actions.appendChild(btnLive);
        actions.appendChild(btnDry);
        row.appendChild(info);
        row.appendChild(actions);
        listEl.appendChild(row);
      }
      box.classList.remove("hidden");
      document.getElementById("connectCard").classList.remove("hidden");
    }

    async function oneClickFacebookLogin() {
      if (!state.oauth_ready) {
        document.getElementById("customAppDetails").open = true;
        toast("Hãy dán mã Token ở ô chính hoặc điền Meta App ID riêng bên dưới.");
        return;
      }
      try {
        const res = await api("/api/oauth-start", {
          method: "POST",
          body: JSON.stringify({ use_default: true }),
        });
        window.location.href = res.auth_url;
      } catch (e) { toast(e.message); }
    }

    async function connectQuickToken() {
      const tok = document.getElementById("quickTokenInput").value.trim();
      if (!tok) { toast("Vui lòng dán Token trước khi bấm."); return; }
      try {
        const res = await api("/api/connect-token", { method: "POST", body: JSON.stringify({ token: tok }) });
        document.getElementById("quickTokenInput").value = "";
        renderCandidatePages(res.pages || []);
        toast("Đã lấy được " + (res.pages ? res.pages.length : 1) + " Fanpage — hãy bấm chọn chế độ vận hành!");
      } catch (e) { toast(e.message); }
    }

    async function selectAndActivatePage(pid, activateMode) {
      try {
        const res = await api("/api/select-page", {
          method: "POST",
          body: JSON.stringify({ page_id: pid, activate_mode: activateMode }),
        });
        document.getElementById("pagePickerBox").classList.add("hidden");
        manualShowConnect = false;
        toast(res.message || "Đã kích hoạt Fanpage!");
        await refreshAll();
      } catch (e) { toast(e.message); }
    }

    async function startSelfOAuth() {
      const appId = document.getElementById("selfAppId").value.trim();
      const appSecret = document.getElementById("selfAppSecret").value.trim();
      if (!appId || !appSecret) { toast("Hãy nhập cả Meta App ID và App Secret riêng của bạn."); return; }
      try {
        const res = await api("/api/oauth-start", {
          method: "POST",
          body: JSON.stringify({ app_id: appId, app_secret: appSecret, use_default: false }),
        });
        window.location.href = res.auth_url;
      } catch (e) { toast(e.message); }
    }

    async function disconnectPage() {
      try {
        await api("/api/disconnect-page", { method: "POST", body: JSON.stringify({}) });
        manualShowConnect = true;
        toast("Đã ngắt kết nối Fanpage khỏi máy này.");
        await refreshAll();
      } catch (e) { toast(e.message); }
    }

    async function toggleWorker() {
      try {
        const act = (state.worker && state.worker.running) ? "stop-worker" : "start-worker";
        const res = await api("/api/action", { method: "POST", body: JSON.stringify({ action: act }) });
        toast(res.message || "Đã cập nhật trạng thái Worker.");
        await refreshAll();
      } catch (e) { toast(e.message); }
    }

    async function refreshAll() {
      const st = await api("/api/status");
      state = st;
      const connected = !!(st.has_token && st.page_id);

      const pageBadge = document.getElementById("pageBadge");
      pageBadge.textContent = connected ? (st.page_name + " (" + st.page_id + ")") : "Chưa kết nối Fanpage";
      pageBadge.className = "pill " + (connected ? "ok" : "warn");

      const w = st.worker || {};
      const workerBadge = document.getElementById("workerBadge");
      workerBadge.textContent = w.running ? ("Worker nền: Đang chạy (PID " + w.pid + ")") : "Worker nền: Đang nghỉ";
      workerBadge.className = "pill " + (w.running ? "ok" : "warn");
      document.getElementById("btnWorkerCtl").textContent = w.running ? "Dừng Worker nền" : "Bật Worker nền";

      const runBadge = document.getElementById("runBadge");
      runBadge.textContent = st.paused ? "Đang tạm dừng (PAUSED)" : "Đang tự động trả lời";
      runBadge.className = "pill " + (st.paused ? "warn" : "ok");

      const modeBadge = document.getElementById("modeBadge");
      modeBadge.textContent = st.dry_run ? "DRY-RUN (Thử nghiệm)" : "LIVE (Trả lời thật)";
      modeBadge.className = "pill " + (st.dry_run ? "warn" : "danger");

      const hasPendingPages = st.pending_pages && st.pending_pages.length > 0;
      if (hasPendingPages) renderCandidatePages(st.pending_pages);
      document.getElementById("connectCard").classList.toggle("hidden", connected && !manualShowConnect && !hasPendingPages);
      document.getElementById("btnDisconnectPage").classList.toggle("hidden", !connected);
      document.getElementById("localOAuthRedirectCode").textContent = "http://localhost:" + (window.location.port || "8825") + "/oauth/callback";
      if (st.meta_app_id) document.getElementById("selfAppId").value = st.meta_app_id;
      document.getElementById("btnOneClickFb").classList.toggle("hidden", !st.oauth_ready);

      document.getElementById("btnTogglePause").textContent = st.paused ? "Bật tự động trả lời" : "Tạm dừng bot";
      document.getElementById("btnToggleDry").textContent = st.dry_run ? "Chuyển sang chế độ LIVE" : "Chuyển về chế độ DRY-RUN";

      document.getElementById("kpiComments").textContent = st.today_summary.comments_replied + " (thử: " + st.today_summary.comments_dry_run + ")";
      document.getElementById("kpiInbox").textContent = st.today_summary.inbox_replied + " (thử: " + st.today_summary.inbox_dry_run + ")";
      document.getElementById("kpiPauses").textContent = st.active_pauses;
      document.getElementById("kpiFailed").textContent = st.today_summary.failed;

      document.getElementById("chkComments").checked = !!st.auto_reply_comments;
      if (document.getElementById("chkLikeComments")) document.getElementById("chkLikeComments").checked = st.auto_like_comments !== false;
      document.getElementById("chkInbox").checked = !!st.auto_reply_inbox;
      document.getElementById("chkPrivateReply").checked = !!st.private_reply_on_comment;
      document.getElementById("chkHidePhone").checked = !!st.hide_phone_comments;
      if (document.getElementById("chkHotLeadAlert")) document.getElementById("chkHotLeadAlert").checked = st.hot_lead_telegram_alert !== false;
      if (document.getElementById("chkReturningMemory")) document.getElementById("chkReturningMemory").checked = st.returning_customer_memory !== false;
      if (document.getElementById("chkMoodGuard")) document.getElementById("chkMoodGuard").checked = st.mood_guard_enabled !== false;
      document.getElementById("chkWebhook").checked = !!st.webhook_enabled;
      document.getElementById("webhookLocalUrl").value = "http://" + st.webhook_host + ":" + st.webhook_port + "/webhook/facebook";
      document.getElementById("verifyTokenBox").value = st.verify_token || "";
      document.getElementById("pollInterval").value = st.poll_interval_seconds;
      document.getElementById("humanPauseMinutes").value = st.human_pause_minutes;
      document.getElementById("reportTime").value = st.daily_report_time;
      document.getElementById("brandName").value = st.brand_name;
      document.getElementById("systemPrompt").value = st.system_prompt;
      if (document.getElementById("rolePresetSelect")) {
        document.getElementById("rolePresetSelect").value = st.role_preset || "custom";
      }
      if (document.getElementById("kbDirBadge")) {
        document.getElementById("kbDirBadge").textContent = st.knowledge_dir || "";
      }
      if (document.getElementById("sheetSyncUrl") && st.knowledge_sheet_url && !document.getElementById("sheetSyncUrl").value) {
        document.getElementById("sheetSyncUrl").value = st.knowledge_sheet_url;
      }
      document.getElementById("fallbackReply").value = st.fallback_reply;
      if (document.getElementById("moodApologyReply")) document.getElementById("moodApologyReply").value = st.mood_apology_reply || "";
      document.getElementById("customAiBaseUrl").value = st.raw_ai_base_url || "";
      document.getElementById("customAiModel").value = st.ai_reply_model || "";

      await Promise.all([loadKbList(), loadPausesAndEvents(), loadReportsAndLogs()]);
    }

    async function toggleBool(key, val) {
      try {
        await api("/api/settings", { method: "POST", body: JSON.stringify({ [key]: val ? "true" : "false" }) });
        toast("Đã cập nhật " + key);
        await refreshAll();
      } catch (e) { toast(e.message); }
    }

    async function saveSettings() {
      try {
        const payload = {
          AUTO_REPLY_COMMENTS: document.getElementById("chkComments").checked ? "true" : "false",
          AUTO_LIKE_COMMENTS: document.getElementById("chkLikeComments") && document.getElementById("chkLikeComments").checked ? "true" : "false",
          AUTO_REPLY_INBOX: document.getElementById("chkInbox").checked ? "true" : "false",
          PRIVATE_REPLY_ON_COMMENT: document.getElementById("chkPrivateReply").checked ? "true" : "false",
          HIDE_PHONE_COMMENTS: document.getElementById("chkHidePhone").checked ? "true" : "false",
          HOT_LEAD_TELEGRAM_ALERT: document.getElementById("chkHotLeadAlert") && document.getElementById("chkHotLeadAlert").checked ? "true" : "false",
          RETURNING_CUSTOMER_MEMORY: document.getElementById("chkReturningMemory") && document.getElementById("chkReturningMemory").checked ? "true" : "false",
          MOOD_GUARD_ENABLED: document.getElementById("chkMoodGuard") && document.getElementById("chkMoodGuard").checked ? "true" : "false",
          WEBHOOK_ENABLED: document.getElementById("chkWebhook").checked ? "true" : "false",
          POLL_INTERVAL_SECONDS: document.getElementById("pollInterval").value,
          HUMAN_PAUSE_MINUTES: document.getElementById("humanPauseMinutes").value,
          DAILY_REPORT_TIME: document.getElementById("reportTime").value,
          BRAND_NAME: document.getElementById("brandName").value,
          ROLE_PRESET: document.getElementById("rolePresetSelect") ? document.getElementById("rolePresetSelect").value : "custom",
          SYSTEM_PROMPT: document.getElementById("systemPrompt").value,
          FALLBACK_REPLY: document.getElementById("fallbackReply").value,
          MOOD_APOLOGY_REPLY: document.getElementById("moodApologyReply") ? document.getElementById("moodApologyReply").value : "",
          AI_REPLY_BASE_URL: document.getElementById("customAiBaseUrl").value.trim(),
          AI_REPLY_MODEL: document.getElementById("customAiModel").value.trim(),
        };
        const aiKey = document.getElementById("customAiKey").value.trim();
        if (aiKey) payload.AI_REPLY_API_KEY = aiKey;
        await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
        document.getElementById("customAiKey").value = "";
        toast("Đã lưu cấu hình thành công.");
        await refreshAll();
      } catch (e) { toast(e.message); }
    }

    async function runAction(action) {
      try {
        const res = await api("/api/action", { method: "POST", body: JSON.stringify({ action }) });
        toast(res.message || "Đã thực thi.");
        await refreshAll();
      } catch (e) { toast(e.message); }
    }

    const ROLE_PRESET_PROMPTS = __ROLE_PRESETS_JSON__;

    function applyRolePreset() {
      const sel = document.getElementById("rolePresetSelect").value;
      if (sel && sel !== "custom" && ROLE_PRESET_PROMPTS[sel]) {
        document.getElementById("systemPrompt").value = ROLE_PRESET_PROMPTS[sel];
      }
    }

    async function uploadKbFiles(inputEl) {
      const files = Array.from(inputEl.files || []);
      if (!files.length) return;
      let okCount = 0;
      for (const f of files) {
        try {
          const buf = await f.arrayBuffer();
          const bytes = new Uint8Array(buf);
          let binary = "";
          for (let i = 0; i < bytes.length; i += 8192) {
            binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
          }
          const b64 = btoa(binary);
          const res = await api("/api/knowledge/upload", {
            method: "POST",
            body: JSON.stringify({ filename: f.name, data_base64: b64 }),
          });
          activeKb = res.name;
          okCount += 1;
        } catch (e) {
          toast("Lỗi tải tệp " + f.name + ": " + e.message);
        }
      }
      inputEl.value = "";
      if (okCount > 0) {
        await loadKbList();
        if (activeKb) await openKb(activeKb);
        toast("Đã nạp " + okCount + " tệp vào OpenClaw Workspace!");
      }
    }

    async function syncGoogleSheet() {
      const url = document.getElementById("sheetSyncUrl").value.trim();
      if (!url) { toast("Hãy dán Link Google Sheet hoặc Google Docs trước."); return; }
      try {
        const res = await api("/api/knowledge/sync-sheet", {
          method: "POST",
          body: JSON.stringify({ url }),
        });
        activeKb = res.file;
        await loadKbList();
        await openKb(activeKb);
        await refreshAll();
        toast("Đã đồng bộ " + res.rows_count + " mục từ Google vào OpenClaw Workspace!");
      } catch (e) { toast(e.message); }
    }

    async function loadKbList() {
      const data = await api("/api/knowledge");
      const listEl = document.getElementById("kbList");
      listEl.innerHTML = "";
      for (const f of data.files || []) {
        const b = document.createElement("button");
        b.textContent = f.name;
        b.style.width = "100%";
        b.style.marginBottom = "6px";
        b.style.textAlign = "left";
        if (f.name === activeKb) b.className = "soft";
        b.onclick = () => openKb(f.name);
        listEl.appendChild(b);
      }
      if (!activeKb && data.files && data.files.length) await openKb(data.files[0].name);
    }

    async function openKb(name) {
      activeKb = name;
      const data = await api("/api/knowledge?name=" + encodeURIComponent(name));
      document.getElementById("kbActiveTitle").textContent = data.name;
      document.getElementById("kbContent").value = data.content || "";
    }

    async function createKb() {
      const name = document.getElementById("newKbName").value.trim();
      if (!name) return;
      await api("/api/knowledge", { method: "POST", body: JSON.stringify({ name, content: "# " + name + "\\n" }) });
      document.getElementById("newKbName").value = "";
      activeKb = name.endsWith(".md") || name.endsWith(".txt") ? name : name + ".md";
      await loadKbList();
      await openKb(activeKb);
      toast("Đã tạo tệp tri thức mới.");
    }

    async function saveKb() {
      if (!activeKb) return;
      await api("/api/knowledge", { method: "POST", body: JSON.stringify({ name: activeKb, content: document.getElementById("kbContent").value }) });
      toast("Đã lưu " + activeKb);
      await loadKbList();
    }

    async function deleteKb() {
      if (!activeKb) return;
      await api("/api/knowledge?name=" + encodeURIComponent(activeKb), { method: "DELETE" });
      toast("Đã xóa " + activeKb);
      activeKb = "";
      document.getElementById("kbActiveTitle").textContent = "Chọn một tệp tri thức";
      document.getElementById("kbContent").value = "";
      await loadKbList();
    }

    async function loadPausesAndEvents() {
      const [pauses, events] = await Promise.all([api("/api/pauses"), api("/api/events")]);
      const pBody = document.getElementById("pauseRows");
      pBody.innerHTML = "";
      for (const p of pauses.items || []) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td><code>${p.thread_id}</code></td><td>${p.user_hash}</td><td>${p.reason}</td><td>${p.permanent ? "Vĩnh viễn" : p.paused_until}</td><td><button class="soft">Gỡ tạm dừng</button></td>`;
        tr.querySelector("button").onclick = () => unpauseThread(p.thread_id);
        pBody.appendChild(tr);
      }
      const eBody = document.getElementById("eventRows");
      eBody.innerHTML = "";
      for (const ev of events.items || []) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${(ev.created_at || "").slice(0, 19).replace("T", " ")}</td><td>${ev.channel}</td><td>${ev.user_hash}</td><td></td><td></td><td>${ev.status}</td>`;
        tr.children[3].textContent = ev.inbound_text || "";
        tr.children[4].textContent = ev.reply_text || "";
        eBody.appendChild(tr);
      }
    }

    async function pauseThread(permanent) {
      const tid = document.getElementById("manualPauseThread").value.trim();
      if (!tid) return;
      await api("/api/pauses", { method: "POST", body: JSON.stringify({ action: "pause", thread_id: tid, permanent }) });
      document.getElementById("manualPauseThread").value = "";
      toast("Đã tạm dừng hội thoại " + tid);
      await refreshAll();
    }

    async function unpauseThread(tid) {
      await api("/api/pauses", { method: "POST", body: JSON.stringify({ action: "unpause", thread_id: tid }) });
      toast("Đã gỡ tạm dừng " + tid);
      await refreshAll();
    }

    async function loadReportsAndLogs() {
      const [reps, logs] = await Promise.all([api("/api/reports"), api("/api/logs")]);
      const rBody = document.getElementById("reportRows");
      rBody.innerHTML = "";
      for (const r of reps.items || []) {
        const s = r.summary || {};
        const tr = document.createElement("tr");
        tr.innerHTML = `<td><strong>${r.report_date}</strong></td><td>${s.comments_replied || 0} (thử: ${s.comments_dry_run || 0})</td><td>${s.inbox_replied || 0} (thử: ${s.inbox_dry_run || 0})</td><td>${s.human_takeovers || 0}</td><td>${r.sent_telegram ? "Đã gửi" : "Chưa"}</td><td><a href="/api/reports/${r.report_date}/download?fmt=csv">CSV</a> · <a href="/api/reports/${r.report_date}/download?fmt=md">MD</a></td>`;
        rBody.appendChild(tr);
      }
      const lBody = document.getElementById("logRows");
      lBody.innerHTML = "";
      for (const l of logs.items || []) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${(l.created_at || "").slice(0, 19).replace("T", " ")}</td><td>${l.level}</td><td>${l.event_type}</td><td></td>`;
        tr.children[3].textContent = l.detail || "";
        lBody.appendChild(tr);
      }
    }

    const urlNotice = new URLSearchParams(window.location.search).get("notice");
    if (urlNotice) {
      toast(urlNotice);
      window.history.replaceState({}, "", "/");
    }
    refreshAll().catch(e => toast(e.message));
  </script>
</body>
</html>
"""


def _allowed_settings_keys() -> set[str]:
    return {
        "PAUSED",
        "DRY_RUN",
        "AUTO_REPLY_COMMENTS",
        "AUTO_LIKE_COMMENTS",
        "AUTO_REPLY_INBOX",
        "PRIVATE_REPLY_ON_COMMENT",
        "HIDE_PHONE_COMMENTS",
        "HOT_LEAD_TELEGRAM_ALERT",
        "RETURNING_CUSTOMER_MEMORY",
        "MOOD_GUARD_ENABLED",
        "MOOD_APOLOGY_REPLY",
        "WEBHOOK_ENABLED",
        "POLL_INTERVAL_SECONDS",
        "HUMAN_PAUSE_MINUTES",
        "DAILY_REPORT_TIME",
        "DAILY_REPORT_TELEGRAM",
        "BRAND_NAME",
        "ROLE_PRESET",
        "SYSTEM_PROMPT",
        "FALLBACK_REPLY",
        "AI_REPLY_API_KEY",
        "AI_REPLY_BASE_URL",
        "AI_REPLY_MODEL",
    }


def _save_connected_page(env_path: Path, page: dict[str, str], *, activate_mode: str = "") -> None:
    updates = {
        "META_ACCESS_TOKEN": page["access_token"],
        "META_PAGE_ID": page["page_id"],
        "META_PAGE_NAME": page["page_name"],
        "BRAND_NAME": page["page_name"],
    }
    if activate_mode == "live":
        updates["PAUSED"] = "false"
        updates["DRY_RUN"] = "false"
    elif activate_mode == "dry_run":
        updates["PAUSED"] = "false"
        updates["DRY_RUN"] = "true"
    update_env_file(env_path, updates)


def create_dashboard_server(
    app_root: Path | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
    csrf_token: str | None = None,
    graph_client: MetaGraphClient | None = None,
) -> http.server.ThreadingHTTPServer:
    cfg = AppConfig.load(app_root)
    ensure_default_knowledge(cfg.knowledge_dir)
    bind_host = host or cfg.dashboard_host or "127.0.0.1"
    bind_port = cfg.dashboard_port if port is None else port
    token = csrf_token or secrets.token_urlsafe(24)

    session_lock = threading.Lock()
    pending_pages: list[dict[str, str]] = []
    oauth_state_box: dict[str, Any] = {
        "nonce": "",
        "redirect_uri": "",
        "app_id": "",
        "app_secret": "",
        "relay_server": None,
    }

    def _get_graph(cur_cfg: AppConfig) -> MetaGraphClient:
        return graph_client or MetaGraphClient(
            graph_base_url=cur_cfg.meta_graph_base_url,
            graph_version=cur_cfg.meta_graph_version,
        )

    def _complete_oauth_callback(qs: dict[str, list[str]], dashboard_base_url: str) -> str:
        cur_cfg = AppConfig.load(app_root)
        db = FanpageDatabase(cur_cfg.db_path)
        err = (qs.get("error_description") or qs.get("error") or [""])[0]
        if err:
            return f"{dashboard_base_url}/?" + urllib.parse.urlencode({"notice": f"Đăng nhập Facebook chưa hoàn tất: {err}"})

        code_val = (qs.get("code") or [""])[0].strip()
        state_val = (qs.get("state") or [""])[0].strip()
        with session_lock:
            expected_nonce = str(oauth_state_box.get("nonce") or "")
            redirect_uri = str(oauth_state_box.get("redirect_uri") or "")
            used_app_id = str(oauth_state_box.get("app_id") or cur_cfg.oauth_app_id)
            used_app_secret = str(oauth_state_box.get("app_secret") or cur_cfg.oauth_app_secret)

        if not code_val or not expected_nonce or not hmac.compare_digest(state_val, expected_nonce):
            return f"{dashboard_base_url}/?" + urllib.parse.urlencode({"notice": "Phiên đăng nhập Facebook không hợp lệ hoặc đã hết hạn."})

        try:
            client = _get_graph(cur_cfg)
            user_tok = client.exchange_oauth_code(
                app_id=used_app_id,
                app_secret=used_app_secret,
                code=code_val,
                redirect_uri=redirect_uri,
            )
            resolved = client.resolve_smart_token(user_tok)
            pages = list(resolved.get("pages") or [])
            if not pages:
                return f"{dashboard_base_url}/?" + urllib.parse.urlencode({"notice": "Tài khoản Facebook này chưa quản lý Fanpage nào."})
            with session_lock:
                pending_pages.clear()
                pending_pages.extend(pages)
            db.log_activity("INFO", "oauth_pages_fetched", f"Lấy được {len(pages)} Fanpage")
            return f"{dashboard_base_url}/?" + urllib.parse.urlencode(
                {"notice": f"Đăng nhập thành công! Đã lấy được {len(pages)} Fanpage — hãy chọn Page cần chăm sóc."}
            )
        except Exception as exc:
            return f"{dashboard_base_url}/?" + urllib.parse.urlencode({"notice": f"Lỗi lấy danh sách Fanpage: {exc}"})

    def _start_relay_callback_listener(dashboard_port: int) -> bool:
        """Start one-shot listener on 127.0.0.1:18765/callback for static browser relay."""
        with session_lock:
            old_srv = oauth_state_box.get("relay_server")
            oauth_state_box["relay_server"] = None
        if old_srv is not None:
            try:
                old_srv.shutdown()
                old_srv.server_close()
            except Exception:
                pass

        dash_url = f"http://127.0.0.1:{dashboard_port}"

        class RelayHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_error(404)
                    return
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
                target_url = _complete_oauth_callback(qs, dash_url)
                self.send_response(302)
                self.send_header("Location", target_url)
                self.end_headers()
                threading.Thread(target=self._shutdown_self, daemon=True).start()

            def _shutdown_self(self) -> None:
                try:
                    self.server.shutdown()
                    self.server.server_close()
                except Exception:
                    pass

        try:
            relay_srv = http.server.ThreadingHTTPServer(("127.0.0.1", OAUTH_RELAY_LOCAL_PORT), RelayHandler)
        except OSError:
            return False

        with session_lock:
            oauth_state_box["relay_server"] = relay_srv
        threading.Thread(target=relay_srv.serve_forever, daemon=True).start()
        return True

    class DashboardHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, body: str, code: int = 200) -> None:
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _redirect(self, location: str) -> None:
            self.send_response(302)
            self.send_header("Location", location)
            self.end_headers()

        def _check_csrf(self) -> bool:
            got = self.headers.get("X-CSRF-Token", "")
            return bool(got) and hmac.compare_digest(got, token)

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                raise ValueError("Invalid Content-Length")
            if length <= 0 or length > 16 * 1024 * 1024:
                raise ValueError("Body size invalid")
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            return data

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            cur_cfg = AppConfig.load(app_root)
            db = FanpageDatabase(cur_cfg.db_path)

            if path == "/":
                presets_map = {k: v["prompt"] for k, v in ROLE_PRESETS.items() if v.get("prompt")}
                page_html = (
                    DASHBOARD_HTML
                    .replace("__CSRF_TOKEN_JSON__", json.dumps(token))
                    .replace("__ROLE_PRESETS_JSON__", json.dumps(presets_map, ensure_ascii=False))
                )
                self._send_html(page_html)
                return

            if path in {"/oauth/callback", "/callback"}:
                srv_port = self.server.server_address[1]
                target = _complete_oauth_callback(qs, f"http://127.0.0.1:{srv_port}")
                self._redirect(target)
                return

            if path == "/api/status":
                raw_env = parse_env_file(cur_cfg.env_path)
                today = current_local_dt(cur_cfg.timezone_offset_hours).strftime("%Y-%m-%d")
                today_events = db.get_events_for_date(today, cur_cfg.timezone_offset_hours)
                today_summary = {
                    "comments_replied": sum(1 for e in today_events if e["channel"] == "comment" and e["status"] == "replied"),
                    "comments_dry_run": sum(1 for e in today_events if e["channel"] == "comment" and e["status"] == "dry_run"),
                    "inbox_replied": sum(1 for e in today_events if e["channel"] == "inbox" and e["status"] == "replied"),
                    "inbox_dry_run": sum(1 for e in today_events if e["channel"] == "inbox" and e["status"] == "dry_run"),
                    "failed": sum(1 for e in today_events if e["status"] == "failed"),
                }
                with session_lock:
                    safe_pending = [{"page_id": p["page_id"], "page_name": p["page_name"]} for p in pending_pages]
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": APP_VERSION,
                        "page_id": cur_cfg.meta_page_id,
                        "page_name": cur_cfg.meta_page_name or cur_cfg.brand_name,
                        "has_token": bool(cur_cfg.meta_access_token),
                        "meta_app_id": cur_cfg.meta_app_id,
                        "oauth_ready": bool(cur_cfg.oauth_app_id and cur_cfg.oauth_app_secret),
                        "bundled_oauth_ready": cur_cfg.bundled_oauth_ready,
                        "paused": cur_cfg.paused,
                        "dry_run": cur_cfg.dry_run,
                        "auto_reply_comments": cur_cfg.auto_reply_comments,
                        "auto_like_comments": cur_cfg.auto_like_comments,
                        "auto_reply_inbox": cur_cfg.auto_reply_inbox,
                        "private_reply_on_comment": cur_cfg.private_reply_on_comment,
                        "hide_phone_comments": cur_cfg.hide_phone_comments,
                        "hot_lead_telegram_alert": cur_cfg.hot_lead_telegram_alert,
                        "returning_customer_memory": cur_cfg.returning_customer_memory,
                        "mood_guard_enabled": cur_cfg.mood_guard_enabled,
                        "mood_apology_reply": cur_cfg.mood_apology_reply,
                        "webhook_enabled": cur_cfg.webhook_enabled,
                        "webhook_host": cur_cfg.webhook_host,
                        "webhook_port": cur_cfg.webhook_port,
                        "verify_token": cur_cfg.meta_verify_token,
                        "poll_interval_seconds": cur_cfg.poll_interval_seconds,
                        "human_pause_minutes": cur_cfg.human_pause_minutes,
                        "daily_report_time": cur_cfg.daily_report_time,
                        "brand_name": cur_cfg.brand_name,
                        "role_preset": cur_cfg.role_preset,
                        "system_prompt": cur_cfg.system_prompt,
                        "knowledge_dir": str(cur_cfg.knowledge_dir),
                        "in_openclaw_workspace": bool(cur_cfg.workspace_knowledge_dir),
                        "knowledge_sheet_url": cur_cfg.knowledge_sheet_url,
                        "last_sheet_sync_at": cur_cfg.last_sheet_sync_at,
                        "fallback_reply": cur_cfg.fallback_reply,
                        "raw_ai_base_url": raw_env.get("AI_REPLY_BASE_URL", ""),
                        "ai_reply_model": cur_cfg.ai_reply_model,
                        "active_pauses": len(db.list_pauses(active_only=True)),
                        "today_summary": today_summary,
                        "worker": get_worker_status(cur_cfg.app_root),
                        "pending_pages": safe_pending,
                    },
                )
                return

            if path == "/api/knowledge":
                name = (qs.get("name") or [""])[0].strip()
                if name:
                    try:
                        content = read_knowledge_file(cur_cfg.knowledge_dir, name)
                        self._send_json(200, {"name": Path(name).name, "content": content})
                    except FileNotFoundError as exc:
                        self._send_json(404, {"error": str(exc)})
                    return
                self._send_json(200, {"files": list_knowledge_files(cur_cfg.knowledge_dir)})
                return

            if path == "/api/pauses":
                self._send_json(200, {"items": db.list_pauses(active_only=True)})
                return

            if path == "/api/events":
                self._send_json(200, {"items": db.get_recent_events(limit=50)})
                return

            if path == "/api/logs":
                self._send_json(200, {"items": db.get_recent_logs(limit=60)})
                return

            if path == "/api/reports":
                self._send_json(200, {"items": db.list_daily_reports(limit=30)})
                return

            if path.startswith("/api/reports/") and path.endswith("/download"):
                parts = [p for p in path.split("/") if p]
                if len(parts) != 4:
                    self._send_json(404, {"error": "Not found"})
                    return
                rep_date = parts[2]
                fmt = (qs.get("fmt") or ["csv"])[0].lower()
                rec = db.get_daily_report(rep_date)
                if not rec:
                    self._send_json(404, {"error": "Report not found"})
                    return
                file_path = Path(rec["csv_path"] if fmt == "csv" else rec["markdown_path"])
                if not file_path.is_file():
                    self._send_json(404, {"error": "Report file missing"})
                    return
                raw = file_path.read_bytes()
                ctype = "text/csv; charset=utf-8" if fmt == "csv" else "text/markdown; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f'attachment; filename="{file_path.name}"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_csrf():
                self._send_json(403, {"error": "CSRF token không hợp lệ"})
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return

            cur_cfg = AppConfig.load(app_root)
            db = FanpageDatabase(cur_cfg.db_path)

            if path == "/api/connect-token":
                raw_tok = str(body.get("token") or "").strip()
                pref_pid = str(body.get("page_id") or "").strip()
                client = _get_graph(cur_cfg)
                try:
                    resolved = client.resolve_smart_token(
                        raw_tok,
                        preferred_page_id=pref_pid,
                        app_id=cur_cfg.oauth_app_id,
                        app_secret=cur_cfg.oauth_app_secret,
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                    return

                pages = list(resolved.get("pages") or [])
                with session_lock:
                    pending_pages.clear()
                    pending_pages.extend(pages)
                safe_list = [{"page_id": p["page_id"], "page_name": p["page_name"]} for p in pages]
                self._send_json(200, {"ok": True, "mode": "choose_page", "pages": safe_list})
                return

            if path == "/api/select-page":
                pid = str(body.get("page_id") or "").strip()
                act_mode = str(body.get("activate_mode") or "").strip().lower()
                with session_lock:
                    picked = next((dict(p) for p in pending_pages if p["page_id"] == pid), None)
                if not picked:
                    self._send_json(400, {"error": "Không tìm thấy Fanpage đã chọn trong phiên hiện tại."})
                    return
                _save_connected_page(cur_cfg.env_path, picked, activate_mode=act_mode)
                with session_lock:
                    pending_pages.clear()
                if act_mode in {"live", "dry_run"}:
                    ensure_worker_running(cur_cfg.app_root)
                mode_label = (
                    "đã BẬT trả lời tự động (LIVE)"
                    if act_mode == "live"
                    else ("đang chạy chế độ Thử nghiệm (Dry-Run)" if act_mode == "dry_run" else "đã lưu kết nối")
                )
                db.log_activity("INFO", "fanpage_selected", f"{picked['page_name']} ({picked['page_id']}) [{act_mode or 'saved'}]")
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "page_id": picked["page_id"],
                        "page_name": picked["page_name"],
                        "message": f"Fanpage '{picked['page_name']}' {mode_label}!",
                    },
                )
                return

            if path == "/api/oauth-start":
                use_default = bool(body.get("use_default", True))
                if not use_default:
                    app_id = str(body.get("app_id") or "").strip()
                    app_secret = str(body.get("app_secret") or "").strip()
                    if not app_id or not app_secret:
                        self._send_json(400, {"error": "Cần điền cả Meta App ID và Meta App Secret riêng của bạn."})
                        return
                    update_env_file(cur_cfg.env_path, {"META_APP_ID": app_id, "META_APP_SECRET": app_secret})
                    use_relay = False
                else:
                    app_id = cur_cfg.oauth_app_id
                    app_secret = cur_cfg.oauth_app_secret
                    if not app_id or not app_secret:
                        self._send_json(400, {"error": "Chưa có cấu hình Meta OAuth. Hãy dán Token hoặc nhập Meta App ID riêng."})
                        return
                    use_relay = cur_cfg.bundled_oauth_ready

                srv_port = self.server.server_address[1]
                if use_relay and _start_relay_callback_listener(srv_port):
                    redirect_uri = OAUTH_RELAY_URL
                else:
                    redirect_uri = f"http://localhost:{srv_port}/oauth/callback"

                nonce = secrets.token_urlsafe(24)
                with session_lock:
                    oauth_state_box["nonce"] = nonce
                    oauth_state_box["redirect_uri"] = redirect_uri
                    oauth_state_box["app_id"] = app_id
                    oauth_state_box["app_secret"] = app_secret

                query = urllib.parse.urlencode(
                    {
                        "client_id": app_id,
                        "redirect_uri": redirect_uri,
                        "scope": ",".join(FACEBOOK_OAUTH_SCOPES),
                        "response_type": "code",
                        "state": nonce,
                    }
                )
                auth_url = f"https://www.facebook.com/{cur_cfg.meta_graph_version}/dialog/oauth?{query}"
                self._send_json(200, {"ok": True, "auth_url": auth_url, "redirect_uri": redirect_uri})
                return

            if path == "/api/disconnect-page":
                update_env_file(
                    cur_cfg.env_path,
                    {"PAUSED": "true"},
                    remove_keys=("META_ACCESS_TOKEN", "META_PAGE_ID", "META_PAGE_NAME"),
                )
                with session_lock:
                    pending_pages.clear()
                db.log_activity("INFO", "fanpage_disconnected", "Người dùng đã ngắt kết nối Fanpage")
                self._send_json(200, {"ok": True})
                return

            if path == "/api/settings":
                allowed = _allowed_settings_keys()
                updates = {k: str(v) for k, v in body.items() if k in allowed}
                if not updates:
                    self._send_json(400, {"error": "Không có trường hợp lệ để cập nhật"})
                    return
                role_preset_val = updates.pop("ROLE_PRESET", "").strip()
                if updates:
                    update_env_file(cur_cfg.env_path, updates)
                prof_updates: dict[str, Any] = {}
                if "SYSTEM_PROMPT" in updates:
                    prof_updates["system_prompt"] = updates["SYSTEM_PROMPT"]
                if "BRAND_NAME" in updates:
                    prof_updates["brand_name"] = updates["BRAND_NAME"]
                if role_preset_val:
                    resolved_rp = resolve_role_preset(role_preset_val)
                    prof_updates["role_preset"] = resolved_rp[0] if resolved_rp else "custom"
                if prof_updates:
                    prof_updates["page_id"] = cur_cfg.meta_page_id
                    prof_updates["page_name"] = cur_cfg.meta_page_name or cur_cfg.brand_name
                    save_page_profile(cur_cfg.knowledge_dir, prof_updates, mirror_dirs=cur_cfg.mirror_dirs)
                if str(updates.get("PAUSED", "")).strip().lower() == "false":
                    ensure_worker_running(cur_cfg.app_root)
                db.log_activity("INFO", "settings_updated", ", ".join(sorted(body.keys())))
                self._send_json(200, {"ok": True})
                return

            if path == "/api/knowledge":
                name = str(body.get("name") or "").strip()
                content = str(body.get("content") or "")
                try:
                    saved = save_knowledge_file(cur_cfg.knowledge_dir, name, content, mirror_dirs=cur_cfg.mirror_dirs)
                    self._send_json(200, {"ok": True, "name": saved.name, "saved_path": str(saved.resolve())})
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/knowledge/upload":
                fname = str(body.get("filename") or "").strip()
                b64_data = str(body.get("data_base64") or "").strip()
                if not fname or not b64_data:
                    self._send_json(400, {"error": "Thiếu tên tệp hoặc dữ liệu tải lên."})
                    return
                try:
                    raw_bytes = base64.b64decode(b64_data)
                    target_name, md_text = extract_document_to_markdown(fname, raw_bytes)
                    saved = save_knowledge_file(cur_cfg.knowledge_dir, target_name, md_text, mirror_dirs=cur_cfg.mirror_dirs)
                    db.log_activity("INFO", "knowledge_uploaded_web", f"{fname} -> {saved}")
                    self._send_json(200, {"ok": True, "name": saved.name, "saved_path": str(saved.resolve()), "chars": len(md_text)})
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/knowledge/sync-sheet":
                sheet_url = str(body.get("url") or "").strip()
                try:
                    fetched = fetch_remote_knowledge(sheet_url, tz_offset_hours=cur_cfg.timezone_offset_hours)
                    saved = save_knowledge_file(
                        cur_cfg.knowledge_dir,
                        fetched["filename"],
                        fetched["markdown"],
                        mirror_dirs=cur_cfg.mirror_dirs,
                    )
                    prof_upd: dict[str, Any] = {
                        "page_id": cur_cfg.meta_page_id,
                        "page_name": cur_cfg.meta_page_name or cur_cfg.brand_name,
                        "knowledge_sheet_url": sheet_url,
                        "last_sheet_sync_at": datetime.now(timezone.utc).isoformat(),
                    }
                    if fetched.get("extracted_role"):
                        prof_upd["system_prompt"] = str(fetched["extracted_role"])
                    save_page_profile(cur_cfg.knowledge_dir, prof_upd, mirror_dirs=cur_cfg.mirror_dirs)
                    db.log_activity("INFO", "knowledge_sheet_synced_web", f"{sheet_url} -> {saved}")
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "file": saved.name,
                            "saved_path": str(saved.resolve()),
                            "rows_count": fetched["rows_count"],
                        },
                    )
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                return

            if path == "/api/pauses":
                act = str(body.get("action") or "").strip()
                tid = str(body.get("thread_id") or "").strip()
                if not tid:
                    self._send_json(400, {"error": "Thiếu thread_id"})
                    return
                if act == "unpause":
                    db.clear_pause(tid)
                    self._send_json(200, {"ok": True})
                    return
                if act == "pause":
                    perm = bool(body.get("permanent", True))
                    if perm:
                        db.set_permanent_pause(tid, permanent=True, reason="dashboard_manual")
                    else:
                        db.set_timed_pause(tid, minutes=cur_cfg.human_pause_minutes, reason="dashboard_manual")
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(400, {"error": "Hành động không hợp lệ"})
                return

            if path == "/api/action":
                act = str(body.get("action") or "").strip()
                if act == "start-worker":
                    st = ensure_worker_running(cur_cfg.app_root)
                    self._send_json(200, {"ok": True, "message": f"Worker chạy nền đã bật (PID {st['pid']}).", "worker": st})
                    return
                if act == "stop-worker":
                    stop_worker(cur_cfg.app_root)
                    self._send_json(200, {"ok": True, "message": "Đã dừng Worker chạy nền."})
                    return
                if act == "run-once":
                    engine = FanpageEngine(cur_cfg, db, graph_client=graph_client)
                    res = engine.process_poll_cycle(force=True)
                    self._send_json(200, {"ok": True, "message": f"Hoàn tất 1 lượt quét: {json.dumps(res, ensure_ascii=False)}", "result": res})
                    return
                if act == "report":
                    res = generate_daily_report(cur_cfg, db, send_telegram=True)
                    msg = "Đã tạo báo cáo" + (" và gửi Telegram Owner." if res["sent_telegram"] else " (chưa cấu hình Telegram Owner).")
                    self._send_json(200, {"ok": True, "message": msg, "result": res})
                    return
                if act == "test-token":
                    if not cur_cfg.meta_access_token:
                        self._send_json(400, {"error": "Chưa kết nối Fanpage. Hãy bấm Đăng nhập Facebook hoặc dán Token ở khung phía trên."})
                        return
                    client = _get_graph(cur_cfg)
                    try:
                        resolved = client.resolve_smart_token(
                            cur_cfg.meta_access_token,
                            preferred_page_id=cur_cfg.meta_page_id,
                            app_id=cur_cfg.oauth_app_id,
                            app_secret=cur_cfg.oauth_app_secret,
                        )
                        if resolved.get("mode") == "connected" and isinstance(resolved.get("page"), dict):
                            page = resolved["page"]
                            updates = {
                                "META_ACCESS_TOKEN": page["access_token"],
                                "META_PAGE_ID": page["page_id"],
                                "META_PAGE_NAME": page["page_name"],
                            }
                            if not cur_cfg.brand_name or cur_cfg.brand_name in {"Fanpage", cur_cfg.meta_page_name}:
                                updates["BRAND_NAME"] = page["page_name"]
                            update_env_file(cur_cfg.env_path, updates)
                            self._send_json(
                                200,
                                {
                                    "ok": True,
                                    "message": f"Kết nối tốt với Fanpage: {page.get('page_name')} ({page.get('page_id')})",
                                },
                            )
                            return
                        pages = list(resolved.get("pages") or [])
                        with _picker_lock:
                            _pending_pages[:] = pages
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "mode": "choose_page",
                                "pages": [{"page_id": p["page_id"], "page_name": p["page_name"]} for p in pages],
                                "message": f"Tìm thấy {len(pages)} Fanpage từ User Token — hãy chọn Fanpage ở khung bên trên.",
                            },
                        )
                    except Exception as exc:
                        self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(400, {"error": f"Không hỗ trợ action: {act}"})
                return

            self._send_json(404, {"error": "Not found"})

        def do_DELETE(self) -> None:  # noqa: N802
            if not self._check_csrf():
                self._send_json(403, {"error": "CSRF token không hợp lệ"})
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/knowledge":
                self._send_json(404, {"error": "Not found"})
                return
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            name = (qs.get("name") or [""])[0].strip()
            cur_cfg = AppConfig.load(app_root)
            try:
                deleted = delete_knowledge_file(cur_cfg.knowledge_dir, name, mirror_dirs=cur_cfg.mirror_dirs)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            if not deleted:
                self._send_json(404, {"error": "Không tìm thấy tệp để xóa"})
                return
            self._send_json(200, {"ok": True})

    return http.server.ThreadingHTTPServer((bind_host, bind_port), DashboardHandler)
