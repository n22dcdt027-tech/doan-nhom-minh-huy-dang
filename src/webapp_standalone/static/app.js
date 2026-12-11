(function () {
  const el = (id) => document.getElementById(id);

  let currentUser = null;
  let permissions = {};
  let debugActive = false;
  let studentsInitialized = false;
  let reportInitialized = false;
  let settingsInitialized = false;
  let debugInitialized = false;
  let profileData = null;
  let adminUsersCache = [];
  let teachersCache = [];
  let availableAdminClasses = [];
  let selectedAdminUserIds = new Set();
  let selectedTeacherId = null;
  let assignModalTarget = null;
  let promptModalHandler = null;
  let loadedStudents = [];
  let loadedReportLogs = [];
  let stuEditMode = false;
  let repEditMode = false;
  let selectedStudentIds = new Set();
  let selectedReportIds = new Set();
  let stuAvailableClasses = [];
  let stuClassesDetail = [];
  let selectedManageClassName = '';
  let lastLiveLogsJson = '';
  let lastAlertsJson = '';
  let clockBaseMs = null;
  let clockSyncedPerfMs = 0;
  let clockUseAmPm = false;
  let clockDebugActive = false;
  let clockDebugFrozen = false;
  let lastRenderedClockText = '';
  let dashboardInFlight = false;

  function isoToDmy(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || '').trim());
    if (!m) return String(iso || '');
    return `${m[3]}/${m[2]}/${m[1]}`;
  }

  function dmyToIso(rawVal) {
    const s = String(rawVal || '').trim();
    if (!s) return '';
    let y;
    let mo;
    let d;
    const mDmy = /^(\d{1,2})[\/\-](\d{1,2})[\/\-](\d{4})$/.exec(s);
    const mIso = /^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})$/.exec(s);
    if (mDmy) {
      d = parseInt(mDmy[1], 10);
      mo = parseInt(mDmy[2], 10);
      y = parseInt(mDmy[3], 10);
    } else if (mIso) {
      y = parseInt(mIso[1], 10);
      mo = parseInt(mIso[2], 10);
      d = parseInt(mIso[3], 10);
    } else {
      return '';
    }
    const dt = new Date(y, mo - 1, d);
    if (dt.getFullYear() !== y || dt.getMonth() !== mo - 1 || dt.getDate() !== d) {
      return '';
    }
    return `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  }

  function setDateInputIso(id, iso) {
    const input = el(id);
    if (!input) return;
    const normIso = dmyToIso(iso) || (/^\d{4}-\d{2}-\d{2}$/.test(String(iso || '').trim()) ? String(iso).trim() : '');
    input.dataset.iso = normIso;
    input.value = normIso ? isoToDmy(normIso) : '';
  }

  function getDateInputIso(id) {
    const input = el(id);
    if (!input) return '';
    const parsed = dmyToIso(input.value);
    if (parsed) {
      input.dataset.iso = parsed;
      return parsed;
    }
    return input.dataset.iso || '';
  }

  // Bộ chọn lịch popup DD/MM/YYYY dùng chung
  let activeCalInputId = null;
  let calViewYear = new Date().getFullYear();
  let calViewMonth = new Date().getMonth();

  function closeDmyCalendar() {
    const pop = el('dmyCalendarPopup');
    if (pop) pop.classList.add('hidden');
    activeCalInputId = null;
  }

  function renderDmyCalendar() {
    const pop = el('dmyCalendarPopup');
    if (!pop || !activeCalInputId) return;
    const selectedIso = getDateInputIso(activeCalInputId);
    const today = new Date();
    const todayIso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;

    const firstDay = new Date(calViewYear, calViewMonth, 1);
    const startWeekday = (firstDay.getDay() + 6) % 7; // Mon=0 .. Sun=6
    const gridStart = new Date(calViewYear, calViewMonth, 1 - startWeekday);

    const dows = ['T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN']
      .map((d, i) => `<div class="dmy-cal-dow${i >= 5 ? ' weekend' : ''}">${d}</div>`)
      .join('');

    const dayButtons = [];
    for (let i = 0; i < 42; i++) {
      const cur = new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i);
      const iso = `${cur.getFullYear()}-${String(cur.getMonth() + 1).padStart(2, '0')}-${String(cur.getDate()).padStart(2, '0')}`;
      const cls = ['dmy-cal-day'];
      if (cur.getMonth() !== calViewMonth) cls.push('outside');
      if (iso === todayIso) cls.push('today');
      if (iso === selectedIso) cls.push('selected');
      dayButtons.push(`<button type="button" class="${cls.join(' ')}" data-iso="${iso}">${cur.getDate()}</button>`);
    }

    pop.innerHTML = `
      <div class="dmy-cal-header">
        <button type="button" class="dmy-cal-nav" data-dir="-1" aria-label="Tháng trước">&lt;</button>
        <span class="dmy-cal-title">Tháng ${String(calViewMonth + 1).padStart(2, '0')} / ${calViewYear}</span>
        <button type="button" class="dmy-cal-nav" data-dir="1" aria-label="Tháng sau">&gt;</button>
      </div>
      <div class="dmy-cal-grid">${dows}${dayButtons.join('')}</div>
    `;

    pop.querySelectorAll('.dmy-cal-nav').forEach((nav) => {
      nav.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const dir = parseInt(nav.dataset.dir, 10) || 0;
        const nextDt = new Date(calViewYear, calViewMonth + dir, 1);
        calViewYear = nextDt.getFullYear();
        calViewMonth = nextDt.getMonth();
        renderDmyCalendar();
      });
    });

    pop.querySelectorAll('.dmy-cal-day').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const targetId = activeCalInputId;
        setDateInputIso(targetId, btn.dataset.iso);
        const inp = el(targetId);
        if (inp) inp.dispatchEvent(new Event('change', { bubbles: true }));
        closeDmyCalendar();
      });
    });
  }

  function openDmyCalendar(inputId, anchorEl) {
    const pop = el('dmyCalendarPopup');
    const inp = el(inputId);
    if (!pop || !inp || inp.disabled) return;
    if (activeCalInputId === inputId && !pop.classList.contains('hidden')) {
      closeDmyCalendar();
      return;
    }
    activeCalInputId = inputId;
    const curIso = getDateInputIso(inputId);
    if (curIso) {
      const [yy, mm] = curIso.split('-').map((x) => parseInt(x, 10));
      calViewYear = yy;
      calViewMonth = mm - 1;
    } else {
      const now = new Date();
      calViewYear = now.getFullYear();
      calViewMonth = now.getMonth();
    }
    renderDmyCalendar();
    pop.classList.remove('hidden');

    const rect = (anchorEl || inp).getBoundingClientRect();
    const popW = pop.offsetWidth || 264;
    const popH = pop.offsetHeight || 260;
    const left = Math.max(8, Math.min(window.innerWidth - popW - 8, rect.left));
    const spaceBelow = window.innerHeight - rect.bottom;
    const top = spaceBelow >= popH + 8
      ? rect.bottom + 4
      : Math.max(8, rect.top - popH - 4);
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  document.querySelectorAll('.dmy-date-input').forEach((inp) => {
    inp.addEventListener('input', () => {
      const digits = inp.value.replace(/\D/g, '').slice(0, 8);
      if (digits.length > 4) {
        inp.value = `${digits.slice(0, 2)}/${digits.slice(2, 4)}/${digits.slice(4)}`;
      } else if (digits.length > 2) {
        inp.value = `${digits.slice(0, 2)}/${digits.slice(2)}`;
      } else {
        inp.value = digits;
      }
      const iso = dmyToIso(inp.value);
      if (iso) inp.dataset.iso = iso;
    });
    inp.addEventListener('blur', () => {
      const iso = dmyToIso(inp.value);
      if (iso) {
        setDateInputIso(inp.id, iso);
      } else if (inp.dataset.iso) {
        setDateInputIso(inp.id, inp.dataset.iso);
      }
    });
  });

  document.querySelectorAll('.dmy-cal-btn').forEach((btn) => {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const targetId = btn.dataset.target;
      openDmyCalendar(targetId, el(targetId)?.parentElement || btn);
    });
  });

  document.addEventListener('click', (ev) => {
    const pop = el('dmyCalendarPopup');
    if (pop && !pop.classList.contains('hidden') && !pop.contains(ev.target)) {
      closeDmyCalendar();
    }
  });

  // Trạng thái Tab Cấu hình
  let settingsSessions = [];
  let currentSessionIdx = 0;
  let regSchedules = [];
  let dbgRegSchedules = [];
  let regModeState = null;
  let mainRegModeState = null;
  let dbgRegModeState = null;

  // Chuyển tab
  const tabBtns = document.querySelectorAll('.tab-btn');
  const tabPanels = document.querySelectorAll('.tab-panel');
  const tabStatusMap = {
    reports: ['repMsg'],
    students: ['stuMsg'],
    settings: ['settingsMsg', 'espTestMsg', 'espWifiMsg', 'espConfigMsg', 'regManualCfgMsg', 'regSchedMsg'],
    debug: ['debugActionMsg', 'dbgMockMsg', 'espActionMsg', 'dbgRegManualMsg', 'dbgRegSchedMsg'],
    profile: ['profAvatarMsg', 'profProfileMsg', 'profPwdMsg', 'profTeachersMsg', 'profUsersMsg'],
  };
  let esp32State = null;
  let espTabInputsLoaded = false;
  let espTabLastThreshKey = '';
  tabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.tab;
      tabBtns.forEach((b) => b.classList.toggle('active', b === btn));
      tabPanels.forEach((p) => p.classList.toggle('active', p.id === `tab-${target}`));
      Object.entries(tabStatusMap).forEach(([tabName, msgIds]) => {
        if (tabName !== target) {
          msgIds.forEach((id) => setStatusMsg(id, '', ''));
        }
      });
      if (target === 'students' && !studentsInitialized) {
        studentsInitialized = true;
        loadStudents();
      } else if (target === 'reports' && !reportInitialized) {
        reportInitialized = true;
        loadReports();
      } else if (target === 'settings' && !settingsInitialized) {
        settingsInitialized = true;
        loadSettings();
      } else if (target === 'debug' && !debugInitialized) {
        debugInitialized = true;
        loadDebugState();
        loadEsp32TabState();
      } else if (target === 'profile') {
        loadProfileTab();
      }
    });
  });

  // Đăng xuất khi người dùng bấm nút hoặc khi đóng tab / đóng trình duyệt
  let suppressClosingBeacon = false;

  function clearTabAuthAndRedirect() {
    suppressClosingBeacon = true;
    try {
      window.sessionStorage.removeItem('sc_tab_session');
    } catch (e) {}
    window.location.href = '/login';
  }

  async function handleLogout() {
    suppressClosingBeacon = true;
    try {
      window.sessionStorage.removeItem('sc_tab_session');
    } catch (e) {}
    try {
      await apiFetch('/api/logout', { method: 'POST', keepalive: true });
    } catch (e) {}
    window.location.href = '/login';
  }
  el('btnLogout').addEventListener('click', handleLogout);
  if (el('btnLogoutMobile')) {
    el('btnLogoutMobile').addEventListener('click', handleLogout);
  }
  window.addEventListener('pagehide', (ev) => {
    if (suppressClosingBeacon || (ev && ev.persisted)) return;
    suppressClosingBeacon = true;
    try {
      navigator.sendBeacon('/api/session/closing');
    } catch (e) {}
  });

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function formatClockText(dt) {
    const pad = (n) => String(n).padStart(2, '0');
    const dd = pad(dt.getDate());
    const mm = pad(dt.getMonth() + 1);
    const yyyy = dt.getFullYear();
    const min = pad(dt.getMinutes());
    const sec = pad(dt.getSeconds());
    let timePart;
    if (clockUseAmPm) {
      const h24 = dt.getHours();
      const ap = h24 < 12 ? 'AM' : 'PM';
      const h12 = pad(h24 % 12 === 0 ? 12 : h24 % 12);
      timePart = `${h12}:${min}:${sec} ${ap}`;
    } else {
      timePart = `${pad(dt.getHours())}:${min}:${sec}`;
    }
    let text = `${timePart} - ${dd}/${mm}/${yyyy}`;
    if (clockDebugActive) {
      text += clockDebugFrozen ? ' [Debug - đóng băng]' : ' [Debug]';
    }
    return text;
  }

  function tickServerClock() {
    if (clockBaseMs === null) return;
    const elapsed = clockDebugFrozen ? 0 : (performance.now() - clockSyncedPerfMs);
    const nextText = formatClockText(new Date(clockBaseMs + elapsed));
    if (nextText !== lastRenderedClockText) {
      lastRenderedClockText = nextText;
      el('serverClock').textContent = nextText;
    }
  }

  function syncClockFromDashboard(d) {
    clockUseAmPm = Boolean(d.use_ampm);
    clockDebugActive = Boolean(d.debug_active);
    clockDebugFrozen = Boolean(d.debug_frozen);
    if (d.server_iso) {
      const parsed = new Date(d.server_iso);
      if (!Number.isNaN(parsed.getTime())) {
        clockBaseMs = parsed.getTime();
        clockSyncedPerfMs = performance.now();
        tickServerClock();
        return;
      }
    }
    el('serverClock').textContent = d.server_time || '--';
  }

  function formatClientError(err) {
    const raw = typeof err === 'string' ? err : (err && err.message ? String(err.message) : '');
    const low = raw.toLowerCase();
    if (
      !raw ||
      (err && err.name === 'AbortError') ||
      low.includes('networkerror when attempting to fetch resource') ||
      low.includes('failed to fetch') ||
      low.includes('network request failed') ||
      low.includes('load failed') ||
      low.includes('err_network') ||
      low.includes('the operation was aborted') ||
      (err && err.name === 'TypeError' && (low.includes('fetch') || low.includes('network')))
    ) {
      return 'Không thể kết nối tới máy chủ Webapp. Vui lòng kiểm tra ứng dụng trên trạm chính và kết nối Wi-Fi.';
    }
    return raw;
  }

  async function apiFetch(url, options) {
    const opts = Object.assign({}, options || {});
    const timeoutMs = typeof opts.timeoutMs === 'number' ? opts.timeoutMs : 8000;
    delete opts.timeoutMs;

    let ctrl = null;
    let timer = null;
    if (timeoutMs > 0 && !opts.signal && typeof AbortController !== 'undefined') {
      ctrl = new AbortController();
      opts.signal = ctrl.signal;
      timer = setTimeout(() => ctrl.abort(), timeoutMs);
    }
    try {
      return await window.fetch(url, opts);
    } catch (err) {
      throw new Error(formatClientError(err));
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function setStatusMsg(nodeId, text, type) {
    const node = el(nodeId);
    if (!node) return;
    const displayText = type === 'err' && text ? formatClientError(text) : (text || '');
    node.textContent = displayText;
    node.className = 'status-msg' + (type === 'ok' ? ' ok' : type === 'err' ? ' err' : '');
  }

  async function initMe() {
    const res = await apiFetch('/api/me', { cache: 'no-store' });
    if (res.status === 401) {
      clearTabAuthAndRedirect();
      return false;
    }
    const data = await res.json();
    currentUser = data.user;
    permissions = data.permissions || {};

    el('userFullName').textContent = currentUser.full_name || currentUser.username;
    el('userRoleLabel').textContent = currentUser.role_label || currentUser.role;

    if (!permissions.can_view_attendance) {
      el('tabBtnStudents').classList.add('hidden');
      el('tabBtnReports').classList.add('hidden');
      el('statsRow').classList.add('hidden');
      el('attendanceBottomGrid').classList.add('hidden');
      el('techNotice').classList.remove('hidden');
    }

    if (permissions.can_edit_students) {
      if (el('btnStuManageClasses')) el('btnStuManageClasses').classList.remove('hidden');
      if (el('btnStuEditMode')) el('btnStuEditMode').classList.remove('hidden');
      if (el('btnStuSaveChanges')) el('btnStuSaveChanges').classList.remove('hidden');
      if (el('btnStuBatchDelete')) el('btnStuBatchDelete').classList.remove('hidden');
    }

    if (permissions.can_settings) {
      el('tabBtnSettings').classList.remove('hidden');
    }

    if (permissions.can_debug) {
      el('tabBtnDebug').classList.remove('hidden');
    }

    if (el('btnSettingsRegManualToggle')) {
      el('btnSettingsRegManualToggle').classList.toggle('hidden', !permissions.can_toggle_reg_manual);
    }

    if (el('profTeacherAssignBox')) {
      el('profTeacherAssignBox').classList.toggle('hidden', !permissions.can_assign_teachers);
    }
    if (el('profAdminMgmtBox')) {
      el('profAdminMgmtBox').classList.toggle('hidden', !permissions.can_manage_users);
    }

    if (currentUser.role === 'teacher') {
      const clsList = currentUser.assigned_classes || [];
      el('teacherScopeInfo').textContent = clsList.length
        ? `Phạm vi lớp được phân công: ${clsList.join(', ')}`
        : 'Chưa được phân công lớp nào';
    }

    return true;
  }

  function renderDebugToggleState(isActive) {
    debugActive = Boolean(isActive);
    el('debugBadge').classList.toggle('hidden', !debugActive);
    const btnToggle = el('btnToggleDebug');
    if (btnToggle) {
      btnToggle.textContent = debugActive ? 'Tắt Chế độ Debug' : 'Bật Chế độ Debug';
    }
    ['dbgClockBox', 'dbgMockBox', 'dbgSimBox', 'dbgUtilBox', 'dbgEspBox', 'dbgRegSchedBox'].forEach((boxId) => {
      const box = el(boxId);
      if (!box) return;
      box.classList.toggle('disabled', !debugActive);
      box.querySelectorAll('input, select, button').forEach((ctrl) => {
        ctrl.disabled = !debugActive;
      });
    });
    if (typeof dbgRegController !== 'undefined') {
      dbgRegController.render();
    }
    if (esp32State) {
      renderEsp32Tab(esp32State, false);
    }
  }

  function renderEsp32Dashboard(esp) {
    if (!esp) return;
    esp32State = esp;

    const connBadge = el('espConnBadge');
    const modeBadge = el('espModeBadge');
    if (connBadge) {
      if (!esp.enabled) {
        connBadge.textContent = 'Đã tắt';
        connBadge.className = 'meta-pill';
      } else if (esp.connected) {
        connBadge.textContent = esp.valid ? 'Đã kết nối · Cảm biến tốt' : 'Đã kết nối · Lỗi cảm biến';
        connBadge.className = esp.valid ? 'meta-pill ok' : 'meta-pill err';
      } else {
        connBadge.textContent = 'Mất kết nối ESP32';
        connBadge.className = 'meta-pill err';
      }
    }
    if (modeBadge) {
      modeBadge.textContent = esp.auto ? 'Chế độ: Tự động' : 'Chế độ: Thủ công';
    }

    el('espTempVal').textContent = esp.temp == null ? '-- °C' : `${Number(esp.temp).toFixed(1)} °C`;
    el('espHumVal').textContent = esp.hum == null ? '-- %' : `${Number(esp.hum).toFixed(1)} %`;
    el('espLuxVal').textContent = esp.lux == null ? '-- lux' : `${Math.round(Number(esp.lux))} lux`;

    const relays = esp.r || [false, false, false];
    const relayNames = ['Đèn', 'Quạt', 'Máy lạnh'];
    relayNames.forEach((name, idx) => {
      const badge = el(`espRelay${idx}Badge`);
      if (!badge) return;
      const isOn = Boolean(relays[idx]);
      badge.textContent = `${name}: ${isOn ? 'BẬT' : 'TẮT'}`;
      badge.className = isOn ? 'relay-item-on' : 'relay-item-off';
    });

    renderEsp32ConfigControls(esp, false);
    if (el('dbgEspBox')) {
      renderEsp32Tab(esp, false);
    }
  }

  function renderEsp32ConfigControls(esp, overwriteInputs) {
    if (!esp || !el('cfgEspThreshBox')) return;
    const threshKey = JSON.stringify([
      esp.lon ?? 300,
      esp.loff ?? 400,
      esp.fon ?? 26,
      esp.foff ?? 25,
      esp.con ?? 30,
      esp.coff ?? 27,
      esp.wait ?? 300,
      esp.beep_attendance !== false,
      esp.beep_stranger !== false,
    ]);
    const threshIds = ['espLon', 'espLoff', 'espFon', 'espFoff', 'espCon', 'espCoff', 'espWait'];
    const isEditingThresh = Boolean(document.activeElement && threshIds.includes(document.activeElement.id));
    if (overwriteInputs || !espTabInputsLoaded || (threshKey !== espTabLastThreshKey && !isEditingThresh)) {
      el('espLon').value = esp.lon ?? 300;
      el('espLoff').value = esp.loff ?? 400;
      el('espFon').value = esp.fon ?? 26;
      el('espFoff').value = esp.foff ?? 25;
      el('espCon').value = esp.con ?? 30;
      el('espCoff').value = esp.coff ?? 27;
      el('espWait').value = esp.wait ?? 300;
      el('chkEspBeepAtt').checked = esp.beep_attendance !== false;
      el('chkEspBeepStranger').checked = esp.beep_stranger !== false;
      espTabInputsLoaded = true;
      espTabLastThreshKey = threshKey;
    }
  }

  function renderEsp32Tab(esp, overwriteInputs) {
    if (!esp || !el('dbgEspBox')) return;
    esp32State = esp;

    const connBadge = el('espTabConnBadge');
    if (connBadge) {
      if (!esp.enabled) {
        connBadge.textContent = 'Đã tắt tích hợp';
        connBadge.className = 'meta-pill';
      } else if (esp.connected) {
        connBadge.textContent = esp.valid ? 'Đã kết nối · Cảm biến tốt' : 'Đã kết nối · Lỗi cảm biến';
        connBadge.className = esp.valid ? 'meta-pill ok' : 'meta-pill err';
      } else {
        connBadge.textContent = 'Mất kết nối ESP32';
        connBadge.className = 'meta-pill err';
      }
    }

    if (el('espTabNetMeta')) {
      el('espTabNetMeta').textContent = `IP ESP32: ${esp.ip || '--'} · Tên miền LAN: ${esp.mdns || 'smartclassroom'}.local`;
    }

    const modeText = el('espTabModeText');
    if (modeText) {
      modeText.textContent = esp.auto ? 'Đang ở: Tự động' : 'Đang ở: Thủ công';
    }

    const btnAuto = el('btnEspAuto');
    const btnManual = el('btnEspManual');
    if (btnAuto && btnManual) {
      btnAuto.className = `btn ${esp.auto ? 'btn-primary' : 'btn-secondary'}`;
      btnManual.className = `btn ${!esp.auto ? 'btn-primary' : 'btn-secondary'}`;
    }

    const relays = esp.r || [false, false, false];
    const relayNames = ['Đèn', 'Quạt', 'Máy lạnh'];
    relayNames.forEach((name, idx) => {
      const btn = el(`btnEspRelay${idx}`);
      if (!btn) return;
      const isOn = Boolean(relays[idx]);
      btn.textContent = `${name}: ${isOn ? 'BẬT' : 'TẮT'}`;
      btn.className = `btn ${isOn ? 'btn-primary' : 'btn-secondary'}`;
      btn.disabled = !debugActive || !esp.enabled || !esp.connected || Boolean(esp.auto);
    });

    renderEsp32ConfigControls(esp, overwriteInputs);
  }

  async function loadEsp32ConfigState() {
    if (!permissions.can_settings) return;
    try {
      const res = await apiFetch('/api/esp32/state', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      if (data.esp32) renderEsp32ConfigControls(data.esp32, true);
    } catch (_) {
      // Bỏ qua lỗi mạng tạm thời khi mới mở tab Cấu hình
    }
  }

  async function loadEsp32TabState() {
    if (!permissions.can_debug) return;
    try {
      const res = await apiFetch('/api/esp32/state', { cache: 'no-store' });
      if (!res.ok) throw new Error('Không thể tải trạng thái ESP32.');
      const data = await res.json();
      if (data.esp32) renderEsp32Tab(data.esp32, true);
    } catch (err) {
      setStatusMsg('espActionMsg', err.message, 'err');
    }
  }

  async function refreshDashboard() {
    if (dashboardInFlight) return;
    dashboardInFlight = true;
    try {
      const res = await apiFetch('/api/dashboard', { cache: 'no-store', timeoutMs: 3500 });
      if (res.status === 401) {
        clearTabAuthAndRedirect();
        return;
      }
      if (!res.ok) throw new Error('Lỗi tải dữ liệu dashboard');
      const d = await res.json();

      syncClockFromDashboard(d);
      renderDebugToggleState(d.debug_active);

      if (d.active_session) {
        el('activeSessionName').textContent = d.active_session.name || '--';
        el('activeSessionName').className = '';
        el('activeSessionHours').textContent = `(${d.active_session.checkin_open} - ${d.active_session.class_end})`;
      } else {
        el('activeSessionName').textContent = 'Ngoài giờ';
        el('activeSessionName').className = 'muted';
        el('activeSessionHours').textContent = '';
      }

      if (d.cameras) {
        const cIn = d.cameras.in || {};
        const cOut = d.cameras.count || {};
        const inStatus = cIn.online ? 'Trực tuyến' : 'Chờ tín hiệu';
        const outStatus = cOut.online ? 'Trực tuyến' : 'Chờ tín hiệu';
        el('camInMeta').textContent = d.debug_active
          ? `${inStatus} · ${cIn.fps || 0} FPS · ${cIn.infer_ms || 0} ms`
          : inStatus;
        el('camOutMeta').textContent = d.debug_active
          ? `${outStatus} · ${cOut.fps || 0} FPS · ${cOut.infer_ms || 0} ms`
          : outStatus;
      }

      el('camHeadcountVal').textContent = String(d.headcount ?? 0);
      el('camHeadcountDelta').textContent = `Biến động: ${d.headcount_delta || 'Ổn định'}`;
      if (d.registration_mode && Array.isArray(d.registration_mode.schedules)) {
        const nextJson = JSON.stringify(d.registration_mode.schedules);
        if (d.debug_active) {
          if (nextJson !== JSON.stringify(dbgRegSchedules)) {
            dbgRegSchedules = d.registration_mode.schedules.slice();
            if (el('dbgRegScheduleBody')) dbgRegController.render();
          }
        } else {
          if (dbgRegSchedules.length) {
            dbgRegSchedules = [];
            if (el('dbgRegScheduleBody')) dbgRegController.render();
          }
          if (dbgRegModeState !== null) {
            dbgRegModeState = null;
            syncManualRegToggleWidgets('dbgRegStatusBadge', 'btnDbgRegManualToggle', null);
          }
          if (nextJson !== JSON.stringify(regSchedules)) {
            regSchedules = d.registration_mode.schedules.slice();
            if (el('cfgRegScheduleBody')) renderRegSchedulesTable();
          }
        }
      }
      renderRegistrationModeUi(d.registration_mode);
      renderEsp32Dashboard(d.esp32);

      if (d.attendance_allowed && d.stats) {
        el('statTotal').textContent = String(d.stats.total ?? 0);
        el('statOntime').textContent = String(d.stats.ontime ?? 0);
        el('statLate').textContent = String(d.stats.late ?? 0);
        el('statEarly').textContent = String(d.stats.early ?? 0);
        el('statAbsent').textContent = String(d.stats.absent ?? 0);

        const logs = d.logs || [];
        el('logCountBadge').textContent = `${logs.length} bản ghi`;
        const logsKey = JSON.stringify(logs);
        if (logsKey !== lastLiveLogsJson) {
          lastLiveLogsJson = logsKey;
          const tbody = el('liveLogsBody');
          if (!logs.length) {
            tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">Chưa có dữ liệu điểm danh hôm nay.</td></tr>';
          } else {
            tbody.innerHTML = logs.map((r) => `
              <tr>
                <td>${escapeHtml(r.session_name)}</td>
                <td>${escapeHtml(r.student_code)}</td>
                <td>${escapeHtml(r.full_name)}</td>
                <td>${escapeHtml(r.class_name)}</td>
                <td>${escapeHtml(r.check_in_time)}</td>
                <td>${escapeHtml(r.check_out_time)}</td>
                <td style="font-weight:700;color:${escapeHtml(r.status_color)}">${escapeHtml(r.status_label)}</td>
              </tr>
            `).join('');
          }
        }

        const card = d.last_card;
        if (card) {
          el('recentName').textContent = card.name || 'Chưa có lượt quét';
          el('recentCode').textContent = `MSSV: ${card.student_code || '--'}`;
          el('recentStatus').textContent = `Trạng thái: ${card.status_label || '--'}`;
          el('recentStatus').style.color = card.status_color || '#4b5563';
          el('recentTime').textContent = `Thời gian: ${card.time_str || '--'}`;
        }

        const alerts = d.alerts || [];
        const alertsKey = JSON.stringify(alerts);
        if (alertsKey !== lastAlertsJson) {
          lastAlertsJson = alertsKey;
          const alertsEl = el('alertsList');
          if (!alerts.length) {
            alertsEl.innerHTML = '<li class="muted">Chưa có cảnh báo nào.</li>';
          } else {
            alertsEl.innerHTML = alerts.map((a) => `
              <li><strong>${escapeHtml(a.time)}</strong> · ${escapeHtml(a.status_label)}: ${escapeHtml(a.description)}</li>
            `).join('');
          }
        }
      }

      if (!getDateInputIso('repDate') && d.today_iso) {
        setDateInputIso('repDate', d.today_iso);
      }
      populateReportFilters(d.classes || [], d.sessions || [], false);
    } catch (err) {
      // Mất kết nối tạm thời với máy chủ
    } finally {
      dashboardInFlight = false;
    }
  }

  function populateReportFilters(classes, sessions, forceRefresh) {
    const clsSel = el('repClass');
    const sessSel = el('repSession');
    if (!forceRefresh && clsSel.options.length > 1 && sessSel.options.length > 1) {
      return;
    }
    const prevCls = clsSel.value;
    const prevSess = sessSel.value;
    clsSel.innerHTML = '<option value="">Tất cả</option>' +
      classes.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
    if (prevCls) clsSel.value = prevCls;

    sessSel.innerHTML = '<option value="">Tất cả</option>' +
      sessions.map((s) => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
    if (prevSess) sessSel.value = prevSess;
  }

  function getReportQueryParams() {
    const params = new URLSearchParams();
    const d = getDateInputIso('repDate');
    const c = el('repClass').value;
    const s = el('repSession').value;
    if (d) params.set('date', d);
    if (c) params.set('class_name', c);
    if (s) params.set('session_id', s);
    return params.toString();
  }

  async function loadReports() {
    if (!permissions.can_view_attendance) return;
    try {
      const qs = getReportQueryParams();
      const res = await apiFetch(`/api/reports?${qs}`, { cache: 'no-store' });
      if (res.status === 401) {
        clearTabAuthAndRedirect();
        return;
      }
      if (!res.ok) throw new Error('Không thể tải báo cáo');
      const data = await res.json();

      populateReportFilters(data.classes || [], data.sessions || [], true);
      const sum = data.summary || {};
      el('repSumTotal').textContent = String(sum.total_records ?? 0);
      el('repSumOntime').textContent = String(sum.ontime ?? 0);
      el('repSumLate').textContent = String(sum.late ?? 0);
      el('repSumEarly').textContent = String(sum.early ?? 0);
      el('repSumAbsent').textContent = String(sum.absent ?? 0);
      if (el('repDebugNotice')) {
        el('repDebugNotice').classList.toggle('hidden', !Boolean(data.debug_active));
      }

      const rows = data.logs || [];
      loadedReportLogs = rows;
      renderReportRows();
    } catch (err) {
      el('reportLogsBody').innerHTML = `<tr><td colspan="11" class="empty-cell">${escapeHtml(err.message)}</td></tr>`;
    }
  }

  function syncReportSelectionUi() {
    const visibleIds = loadedReportLogs.map((r) => Number(r.id));
    selectedReportIds.forEach((id) => {
      if (!visibleIds.includes(id)) selectedReportIds.delete(id);
    });
    const allChecked = visibleIds.length > 0 && visibleIds.every((id) => selectedReportIds.has(id));
    el('chkRepSelectAll').checked = allChecked;
    const cnt = selectedReportIds.size;
    const btnDel = el('btnRepBatchDelete');
    if (btnDel) {
      btnDel.disabled = false;
      btnDel.textContent = cnt > 0 ? `Xóa ${cnt} bản ghi` : 'Xóa điểm danh';
    }
  }

  function renderReportRows() {
    const rows = loadedReportLogs || [];
    el('repChkHeader').classList.toggle('hidden', !repEditMode);
    el('btnRepEditMode').textContent = repEditMode ? 'Thoát chỉnh sửa' : 'Chỉnh sửa danh sách';

    const tbody = el('reportLogsBody');
    const colSpan = repEditMode ? 11 : 10;
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="${colSpan}" class="empty-cell">Không có dữ liệu phù hợp bộ lọc.</td></tr>`;
      syncReportSelectionUi();
      return;
    }

    tbody.innerHTML = rows.map((r, idx) => {
      const checked = selectedReportIds.has(Number(r.id)) ? 'checked' : '';
      return `
        <tr>
          ${repEditMode ? `<td class="text-center chk-col"><input type="checkbox" class="row-chk rep-row-chk" value="${r.id}" ${checked}></td>` : ''}
          <td>${idx + 1}</td>
          <td>${escapeHtml(r.student_code)}</td>
          <td>${escapeHtml(r.full_name)}</td>
          <td>${escapeHtml(r.class_name)}</td>
          <td>${escapeHtml(isoToDmy(r.date))}</td>
          <td>${escapeHtml(r.session_name)}</td>
          <td>${escapeHtml(r.check_in_time)}</td>
          <td>${escapeHtml(r.check_out_time)}</td>
          <td style="font-weight:700;color:${escapeHtml(r.status_color)}">${escapeHtml(r.status_label)}</td>
          <td>${escapeHtml(r.note)}</td>
        </tr>
      `;
    }).join('');

    if (repEditMode) {
      tbody.querySelectorAll('.rep-row-chk').forEach((chk) => {
        chk.addEventListener('change', () => {
          const id = Number(chk.value);
          if (chk.checked) selectedReportIds.add(id);
          else selectedReportIds.delete(id);
          syncReportSelectionUi();
        });
      });
    }
    syncReportSelectionUi();
  }

  el('btnRepEditMode').addEventListener('click', () => {
    repEditMode = !repEditMode;
    if (!repEditMode) selectedReportIds.clear();
    setStatusMsg('repMsg', '', '');
    renderReportRows();
  });

  el('chkRepSelectAll').addEventListener('change', () => {
    const checkAll = el('chkRepSelectAll').checked;
    selectedReportIds.clear();
    if (checkAll) {
      loadedReportLogs.forEach((r) => selectedReportIds.add(Number(r.id)));
    }
    renderReportRows();
  });

  el('btnRepBatchDelete').addEventListener('click', async () => {
    const ids = Array.from(selectedReportIds);
    const targetDate = getDateInputIso('repDate');
    const targetClass = el('repClass').value;
    const displayDate = isoToDmy(targetDate);
    try {
      if (ids.length > 0) {
        if (!window.confirm(`Bạn có chắc muốn xóa ${ids.length} bản ghi điểm danh đã chọn vào ngày ${displayDate}?`)) return;
        const res = await apiFetch('/api/reports/batch-delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể xóa điểm danh.');
        selectedReportIds.clear();
        setStatusMsg('repMsg', `Đã xóa thành công ${data.deleted} bản ghi điểm danh.`, 'ok');
      } else {
        if (!loadedReportLogs.length) {
          setStatusMsg('repMsg', `Không có bản ghi điểm danh nào trong ngày ${displayDate}.`, 'err');
          return;
        }
        const scopeDesc = targetClass ? ` thuộc lớp ${targetClass}` : '';
        if (!window.confirm(`Bạn chưa chọn dòng cụ thể nào. Bạn có muốn xóa toàn bộ bản ghi điểm danh ngày ${displayDate}${scopeDesc}?`)) return;
        const res = await apiFetch('/api/reports/delete-by-date', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ date: targetDate, class_name: targetClass }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể xóa điểm danh.');
        selectedReportIds.clear();
        setStatusMsg('repMsg', `Đã xóa toàn bộ ${data.deleted} bản ghi điểm danh của ngày ${displayDate}.`, 'ok');
      }
      await loadReports();
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('repMsg', err.message, 'err');
    }
  });

  if (el('btnRepMarkAbsent')) {
    el('btnRepMarkAbsent').addEventListener('click', async () => {
      const targetDate = getDateInputIso('repDate');
      const targetClass = el('repClass').value;
      const sessVal = el('repSession').value;
      if (!targetDate) {
        setStatusMsg('repMsg', 'Vui lòng chọn ngày hợp lệ.', 'err');
        return;
      }
      el('btnRepMarkAbsent').disabled = true;
      setStatusMsg('repMsg', 'Đang chốt danh sách vắng...', '');
      try {
        const res = await apiFetch('/api/reports/mark-absent', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            date: targetDate,
            class_name: targetClass,
            session_id: sessVal ? Number(sessVal) : null,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể chốt danh sách vắng.');
        setStatusMsg('repMsg', data.message || 'Đã chốt danh sách vắng.', 'ok');
        await loadReports();
        await refreshDashboard();
      } catch (err) {
        setStatusMsg('repMsg', err.message, 'err');
      } finally {
        el('btnRepMarkAbsent').disabled = false;
      }
    });
  }

  el('reportFilterForm').addEventListener('submit', (e) => {
    e.preventDefault();
    loadReports();
  });
  if (el('repDate')) el('repDate').addEventListener('change', loadReports);
  if (el('repClass')) el('repClass').addEventListener('change', loadReports);
  if (el('repSession')) el('repSession').addEventListener('change', loadReports);

  el('btnExportExcel').addEventListener('click', () => {
    const qs = getReportQueryParams();
    const dlLink = document.createElement('a');
    dlLink.href = `/api/reports/export?${qs}`;
    dlLink.download = '';
    dlLink.style.display = 'none';
    document.body.appendChild(dlLink);
    dlLink.click();
    document.body.removeChild(dlLink);
  });

  // ==================== TAB DANH SÁCH SINH VIÊN ====================

  function populateStudentClassSelects(classes) {
    stuAvailableClasses = Array.isArray(classes) ? classes.slice() : [];
    const filterSel = el('stuClassFilter');
    const prevFilter = filterSel.value;
    filterSel.innerHTML = '<option value="">Tất cả</option>' +
      stuAvailableClasses.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
    if (prevFilter && stuAvailableClasses.includes(prevFilter)) filterSel.value = prevFilter;
  }

  function renderClassesModalTable() {
    const tbody = el('stuClassesTableBody');
    if (!tbody) return;
    if (!stuClassesDetail.length) {
      selectedManageClassName = '';
      tbody.innerHTML = '<tr><td colspan="3" class="empty-cell">Chưa có lớp học nào.</td></tr>';
      if (el('btnStuDelClass')) el('btnStuDelClass').disabled = true;
      return;
    }
    if (selectedManageClassName && !stuClassesDetail.some((c) => c.name === selectedManageClassName)) {
      selectedManageClassName = '';
    }
    tbody.innerHTML = stuClassesDetail.map((c) => {
      const selCls = c.name === selectedManageClassName ? 'selectable-row selected-row' : 'selectable-row';
      return `<tr class="${selCls}" data-cname="${escapeHtml(c.name)}">
        <td class="text-center">${c.id}</td>
        <td>${escapeHtml(c.name)}</td>
        <td class="text-center">${c.student_count ?? 0}</td>
      </tr>`;
    }).join('');
    tbody.querySelectorAll('tr[data-cname]').forEach((tr) => {
      tr.addEventListener('click', () => {
        selectedManageClassName = tr.dataset.cname || '';
        renderClassesModalTable();
      });
    });
    if (el('btnStuDelClass')) {
      el('btnStuDelClass').disabled = !selectedManageClassName;
    }
  }

  async function loadStudents() {
    if (!permissions.can_view_students) return;
    try {
      const params = new URLSearchParams();
      const cls = el('stuClassFilter').value;
      if (cls) params.set('class_name', cls);

      const res = await apiFetch(`/api/students?${params.toString()}`, { cache: 'no-store' });
      if (res.status === 401) {
        clearTabAuthAndRedirect();
        return;
      }
      if (!res.ok) throw new Error('Không thể tải danh sách sinh viên.');
      const data = await res.json();

      loadedStudents = data.students || [];
      stuClassesDetail = data.classes_detail || [];
      populateStudentClassSelects(data.classes || []);
      renderClassesModalTable();
      el('stuCountBadge').textContent = `Tổng số sinh viên: ${loadedStudents.length}`;
      renderStudentRows(Boolean(data.can_edit));
      return true;
    } catch (err) {
      setStatusMsg('stuMsg', err.message, 'err');
      return false;
    }
  }

  function syncStudentSelectionUi() {
    const visibleIds = loadedStudents.map((s) => Number(s.id));
    selectedStudentIds.forEach((id) => {
      if (!visibleIds.includes(id)) selectedStudentIds.delete(id);
    });
    const allChecked = visibleIds.length > 0 && visibleIds.every((id) => selectedStudentIds.has(id));
    el('chkStuSelectAll').checked = allChecked;
    const cnt = selectedStudentIds.size;
    const btnDel = el('btnStuBatchDelete');
    if (btnDel) {
      btnDel.disabled = !stuEditMode || cnt === 0;
      btnDel.textContent = cnt > 0 ? `Xóa ${cnt} sinh viên` : 'Xóa sinh viên đã chọn';
    }
  }

  function renderStudentRows(canEdit) {
    const editing = Boolean(canEdit && stuEditMode);
    el('stuChkHeader').classList.toggle('hidden', !editing);
    if (el('btnStuEditMode')) {
      el('btnStuEditMode').textContent = editing ? 'Thoát chỉnh sửa' : 'Chỉnh sửa danh sách';
    }
    if (el('btnStuSaveChanges')) {
      el('btnStuSaveChanges').disabled = !editing;
    }
    if (el('stuEditHint')) {
      el('stuEditHint').classList.toggle('hidden', !canEdit);
      el('stuEditHint').classList.toggle('editing', editing);
      el('stuEditHint').textContent = editing
        ? 'Đang chỉnh sửa: sửa trực tiếp MSSV, Họ và Tên, Lớp trên bảng hoặc tích checkbox để chọn nhiều dòng.'
        : "Chế độ xem. Nhấn 'Chỉnh sửa danh sách' để sửa thông tin trực tiếp trên bảng.";
    }

    const tbody = el('stuTableBody');
    const colSpan = editing ? 5 : 4;
    if (!loadedStudents.length) {
      tbody.innerHTML = `<tr><td colspan="${colSpan}" class="empty-cell">Không có sinh viên nào phù hợp.</td></tr>`;
      syncStudentSelectionUi();
      return;
    }

    tbody.innerHTML = loadedStudents.map((s, idx) => {
      const checked = selectedStudentIds.has(Number(s.id)) ? 'checked' : '';
      if (editing) {
        const clsOptions = ['<option value="">Chưa xếp lớp</option>']
          .concat(
            stuAvailableClasses.map((c) => {
              const sel = c === (s.class_name || '') ? 'selected' : '';
              return `<option value="${escapeHtml(c)}" ${sel}>${escapeHtml(c)}</option>`;
            })
          )
          .join('');
        return `
          <tr data-stu-id="${s.id}">
            <td class="text-center chk-col"><input type="checkbox" class="row-chk stu-row-chk" value="${s.id}" ${checked}></td>
            <td>${idx + 1}</td>
            <td><input type="text" class="cell-edit-input stu-in-code" value="${escapeHtml(s.student_code)}"></td>
            <td><input type="text" class="cell-edit-input stu-in-name" value="${escapeHtml(s.full_name)}"></td>
            <td><select class="cell-edit-select stu-in-class">${clsOptions}</select></td>
          </tr>
        `;
      }
      return `
        <tr>
          <td>${idx + 1}</td>
          <td>${escapeHtml(s.student_code)}</td>
          <td>${escapeHtml(s.full_name)}</td>
          <td>${escapeHtml(s.class_name || '--')}</td>
        </tr>
      `;
    }).join('');

    if (editing) {
      tbody.querySelectorAll('.stu-row-chk').forEach((chk) => {
        chk.addEventListener('change', () => {
          const id = Number(chk.value);
          if (chk.checked) selectedStudentIds.add(id);
          else selectedStudentIds.delete(id);
          syncStudentSelectionUi();
        });
      });
    }
    syncStudentSelectionUi();
  }

  el('btnStuEditMode').addEventListener('click', () => {
    if (!permissions.can_edit_students) return;
    stuEditMode = !stuEditMode;
    if (!stuEditMode) selectedStudentIds.clear();
    setStatusMsg('stuMsg', '', '');
    renderStudentRows(true);
  });

  if (el('btnStuSaveChanges')) {
    el('btnStuSaveChanges').addEventListener('click', async () => {
      if (!permissions.can_edit_students || !stuEditMode) return;
      const rows = Array.from(document.querySelectorAll('#stuTableBody tr[data-stu-id]')).map((tr) => ({
        id: Number(tr.dataset.stuId),
        student_code: (tr.querySelector('.stu-in-code')?.value || '').trim(),
        full_name: (tr.querySelector('.stu-in-name')?.value || '').trim(),
        class_name: tr.querySelector('.stu-in-class')?.value || '',
      }));
      el('btnStuSaveChanges').disabled = true;
      setStatusMsg('stuMsg', 'Đang lưu thay đổi...', '');
      try {
        const res = await apiFetch('/api/students/batch', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ students: rows }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể lưu danh sách sinh viên.');
        stuEditMode = false;
        selectedStudentIds.clear();
        setStatusMsg('stuMsg', data.message || 'Đã lưu thay đổi.', 'ok');
        await loadStudents();
        await refreshDashboard();
      } catch (err) {
        setStatusMsg('stuMsg', err.message, 'err');
        if (el('btnStuSaveChanges')) el('btnStuSaveChanges').disabled = false;
      }
    });
  }

  el('chkStuSelectAll').addEventListener('change', () => {
    const checkAll = el('chkStuSelectAll').checked;
    selectedStudentIds.clear();
    if (checkAll) {
      loadedStudents.forEach((s) => selectedStudentIds.add(Number(s.id)));
    }
    renderStudentRows(Boolean(permissions.can_edit_students));
  });

  el('btnStuBatchDelete').addEventListener('click', async () => {
    const ids = Array.from(selectedStudentIds);
    if (!ids.length) return;
    if (!window.confirm(`Bạn có chắc muốn xóa ${ids.length} sinh viên đã chọn khỏi hệ thống?`)) return;
    try {
      const res = await apiFetch('/api/students/batch-delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể xóa sinh viên.');
      selectedStudentIds.clear();
      setStatusMsg('stuMsg', `Đã xóa ${data.deleted} sinh viên khỏi hệ thống.`, 'ok');
      await loadStudents();
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('stuMsg', err.message, 'err');
    }
  });

  el('stuClassFilter').addEventListener('change', loadStudents);
  el('btnStuRefresh').addEventListener('click', loadStudents);

  if (el('btnStuManageClasses')) {
    el('btnStuManageClasses').addEventListener('click', () => {
      selectedManageClassName = '';
      setStatusMsg('stuClassModalMsg', '', '');
      if (el('stuNewClassInput')) el('stuNewClassInput').value = '';
      renderClassesModalTable();
      openProfModal('stuManageClassesCard');
      loadStudents().then((ok) => {
        if (!ok) {
          const msg = el('stuMsg') ? el('stuMsg').textContent : '';
          if (msg && el('stuManageClassesCard') && !el('stuManageClassesCard').classList.contains('hidden')) {
            setStatusMsg('stuClassModalMsg', msg, 'err');
          }
        }
      });
    });
  }
  if (el('btnStuCloseClassModal')) {
    el('btnStuCloseClassModal').addEventListener('click', closeProfModals);
  }

  el('btnStuAddClass').addEventListener('click', async () => {
    const name = el('stuNewClassInput').value.trim();
    if (!name) {
      setStatusMsg('stuClassModalMsg', 'Vui lòng nhập tên lớp mới.', 'err');
      return;
    }
    try {
      const res = await apiFetch('/api/classes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể thêm lớp.');
      el('stuNewClassInput').value = '';
      setStatusMsg('stuClassModalMsg', data.message || `Đã thêm lớp ${name}.`, 'ok');
      await loadStudents();
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('stuClassModalMsg', err.message, 'err');
    }
  });

  el('btnStuDelClass').addEventListener('click', async () => {
    const name = selectedManageClassName;
    if (!name) {
      setStatusMsg('stuClassModalMsg', 'Vui lòng chọn một lớp trong danh sách để xóa.', 'err');
      return;
    }
    if (!window.confirm(`Bạn có chắc chắn muốn xóa lớp "${name}"?`)) return;
    try {
      const res = await apiFetch(`/api/classes/${encodeURIComponent(name)}`, { method: 'DELETE' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể xóa lớp.');
      selectedManageClassName = '';
      setStatusMsg('stuClassModalMsg', data.message || `Đã xóa lớp ${name}.`, 'ok');
      await loadStudents();
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('stuClassModalMsg', err.message, 'err');
    }
  });

  // ==================== TAB CẤU HÌNH ====================

  function syncCurrentSessionFromInputs() {
    if (!settingsSessions.length || currentSessionIdx < 0 || currentSessionIdx >= settingsSessions.length) return;
    const s = settingsSessions[currentSessionIdx];
    s.name = el('cfgSessionName').value.trim() || s.name;
    s.checkin_open = el('cfgCheckinOpen').value;
    s.class_start = el('cfgClassStart').value;
    s.late_threshold = el('cfgLateThreshold').value;
    s.checkin_cutoff = el('cfgCheckinCutoff').value;
    s.early_threshold = el('cfgEarlyThreshold').value;
    s.class_end = el('cfgClassEnd').value;
    s.transition_cutoff = el('cfgTransitionCutoff').value;
  }

  function renderSessionForm() {
    const sel = el('cfgSessionSelect');
    sel.innerHTML = settingsSessions.map((s, idx) => `<option value="${idx}">${escapeHtml(s.name || `Ca ${idx + 1}`)}</option>`).join('');
    if (currentSessionIdx >= settingsSessions.length) currentSessionIdx = Math.max(0, settingsSessions.length - 1);
    sel.value = String(currentSessionIdx);

    const s = settingsSessions[currentSessionIdx];
    if (!s) return;
    el('cfgSessionName').value = s.name || '';
    el('cfgCheckinOpen').value = s.checkin_open || '06:30';
    el('cfgClassStart').value = s.class_start || '07:30';
    el('cfgLateThreshold').value = s.late_threshold || '07:45';
    el('cfgCheckinCutoff').value = s.checkin_cutoff || '08:15';
    el('cfgEarlyThreshold').value = s.early_threshold || '11:15';
    el('cfgClassEnd').value = s.class_end || '11:30';
    el('cfgTransitionCutoff').value = s.transition_cutoff || '12:00';
    el('btnDelSession').disabled = settingsSessions.length <= 1;
  }

  function syncAntiSpoofInput() {
    el('cfgSpoofThresh').disabled = !el('cfgAntiSpoof').checked;
  }

  function syncStrictnessFromDetail() {
    const r = Number(el('cfgMaxRoll').value);
    const y = Number(el('cfgMaxYaw').value);
    if (r === 25 && y === 40) el('cfgStrictness').value = 'lenient';
    else if (r === 15 && y === 30) el('cfgStrictness').value = 'standard';
    else if (r === 10 && y === 20) el('cfgStrictness').value = 'strict';
    else el('cfgStrictness').value = 'custom';
  }

  el('cfgStrictness').addEventListener('change', () => {
    const p = el('cfgStrictness').value;
    if (p === 'lenient') {
      el('cfgMaxRoll').value = 25;
      el('cfgMaxYaw').value = 40;
    } else if (p === 'standard') {
      el('cfgMaxRoll').value = 15;
      el('cfgMaxYaw').value = 30;
    } else if (p === 'strict') {
      el('cfgMaxRoll').value = 10;
      el('cfgMaxYaw').value = 20;
    }
  });
  el('cfgMaxRoll').addEventListener('input', syncStrictnessFromDetail);
  el('cfgMaxYaw').addEventListener('input', syncStrictnessFromDetail);
  el('cfgAntiSpoof').addEventListener('change', syncAntiSpoofInput);

  el('cfgSessionSelect').addEventListener('change', () => {
    syncCurrentSessionFromInputs();
    currentSessionIdx = Number(el('cfgSessionSelect').value) || 0;
    renderSessionForm();
  });

  el('cfgSessionName').addEventListener('input', () => {
    if (!settingsSessions[currentSessionIdx]) return;
    settingsSessions[currentSessionIdx].name = el('cfgSessionName').value;
    const opt = el('cfgSessionSelect').options[currentSessionIdx];
    if (opt) opt.textContent = el('cfgSessionName').value || `Ca ${currentSessionIdx + 1}`;
  });

  el('btnAddSession').addEventListener('click', () => {
    syncCurrentSessionFromInputs();
    const last = settingsSessions[settingsSessions.length - 1];
    let startHour = 18;
    if (last && last.class_end) {
      const h = parseInt(last.class_end.split(':')[0], 10);
      if (!Number.isNaN(h)) startHour = Math.min(21, h + 1);
    }
    const pad = (n) => String(n).padStart(2, '0');
    settingsSessions.push({
      id: null,
      name: `Ca ${settingsSessions.length + 1}`,
      checkin_open: `${pad(startHour)}:00`,
      class_start: `${pad(startHour)}:30`,
      late_threshold: `${pad(startHour)}:45`,
      checkin_cutoff: `${pad(Math.min(23, startHour + 1))}:00`,
      early_threshold: `${pad(Math.min(23, startHour + 1))}:30`,
      class_end: `${pad(Math.min(23, startHour + 2))}:00`,
      transition_cutoff: `${pad(Math.min(23, startHour + 2))}:30`,
      is_active: 1,
    });
    currentSessionIdx = settingsSessions.length - 1;
    renderSessionForm();
  });

  el('btnDelSession').addEventListener('click', () => {
    if (settingsSessions.length <= 1) return;
    settingsSessions.splice(currentSessionIdx, 1);
    currentSessionIdx = Math.max(0, currentSessionIdx - 1);
    renderSessionForm();
  });

  function classifyCameraSource(rawVal) {
    const raw = String(rawVal ?? '').trim();
    if (/^\d+$/.test(raw)) {
      return { type: 'webcam', idx: Math.max(0, Math.min(9, parseInt(raw, 10))) };
    }
    if (
      /\.(mp4|avi|mkv|mov)$/i.test(raw)
      || /^[a-zA-Z]:[\\/]/.test(raw)
      || raw.startsWith('/')
      || raw.startsWith('\\')
    ) {
      return { type: 'file', file: raw };
    }
    return { type: 'ip', url: raw };
  }

  function syncCameraSourceVisibility(prefix) {
    const sel = el(`cfgCam${prefix}Type`);
    if (!sel) return;
    const t = sel.value;
    el(`cam${prefix}OptWebcam`).classList.toggle('hidden', t !== 'webcam');
    el(`cam${prefix}OptIp`).classList.toggle('hidden', t !== 'ip');
    el(`cam${prefix}OptFile`).classList.toggle('hidden', t !== 'file');
  }

  function setCameraSourceUi(prefix, rawVal) {
    const info = classifyCameraSource(rawVal);
    el(`cfgCam${prefix}Type`).value = info.type;
    if (info.type === 'webcam') {
      el(`cfgCam${prefix}Idx`).value = String(info.idx);
    } else if (info.type === 'ip') {
      el(`cfgCam${prefix}Url`).value = info.url;
    } else {
      el(`cfgCam${prefix}File`).value = info.file;
    }
    syncCameraSourceVisibility(prefix);
  }

  function getCameraSourceValue(prefix, labelName) {
    const t = el(`cfgCam${prefix}Type`).value;
    if (t === 'webcam') {
      const n = Math.max(0, Math.min(9, parseInt(el(`cfgCam${prefix}Idx`).value || '0', 10) || 0));
      el(`cfgCam${prefix}Idx`).value = String(n);
      return String(n);
    }
    if (t === 'ip') {
      const url = el(`cfgCam${prefix}Url`).value.trim();
      if (!url) throw new Error(`Vui lòng nhập URL cho ${labelName} hoặc chọn loại nguồn khác.`);
      return url;
    }
    const fpath = el(`cfgCam${prefix}File`).value.trim();
    if (!fpath) throw new Error(`Vui lòng chọn hoặc nhập đường dẫn tệp video cho ${labelName}.`);
    return fpath;
  }

  ['In', 'Out'].forEach((prefix) => {
    el(`cfgCam${prefix}Type`).addEventListener('change', () => syncCameraSourceVisibility(prefix));
    el(`btnCam${prefix}Browse`).addEventListener('click', () => {
      el(`inpCam${prefix}Upload`).click();
    });
    el(`inpCam${prefix}Upload`).addEventListener('change', async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      const form = new FormData();
      form.append('file', file);
      setStatusMsg('settingsMsg', `Đang tải lên ${file.name}...`, '');
      try {
        const res = await apiFetch('/api/settings/upload-video', { method: 'POST', body: form, timeoutMs: 0 });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể tải tệp video.');
        el(`cfgCam${prefix}Type`).value = 'file';
        el(`cfgCam${prefix}File`).value = data.path;
        syncCameraSourceVisibility(prefix);
        setStatusMsg('settingsMsg', 'Đã chọn tệp video. Bấm Lưu cấu hình hệ thống để áp dụng.', 'ok');
      } catch (err) {
        setStatusMsg('settingsMsg', err.message, 'err');
      } finally {
        ev.target.value = '';
      }
    });
  });

  async function loadSettings() {
    if (!permissions.can_settings) return;
    try {
      const res = await apiFetch('/api/settings', { cache: 'no-store' });
      if (!res.ok) throw new Error('Không thể tải cấu hình hệ thống.');
      const data = await res.json();
      settingsSessions = data.sessions || [];
      currentSessionIdx = 0;
      renderSessionForm();

      const cfg = data.settings || {};
      el('cfgUseAmPm').checked = Boolean(cfg.use_ampm);
      setCameraSourceUi('In', cfg.camera_in ?? '0');
      setCameraSourceUi('Out', cfg.camera_out ?? '1');
      el('cfgFaceThreshold').value = cfg.face_threshold ?? 0.55;
      el('cfgVerifyDuration').value = cfg.verification_duration ?? 3.0;
      el('cfgVerifyRatio').value = cfg.verification_ratio ?? 70;
      el('cfgHeadcountConf').value = cfg.headcount_conf ?? 0.25;
      el('cfgAntiSpoof').checked = Boolean(cfg.anti_spoofing_enabled);
      el('cfgSpoofThresh').value = cfg.spoof_threshold ?? 0.85;
      syncAntiSpoofInput();

      el('cfgMinFaceSize').value = cfg.min_face_size_pct ?? 18;
      el('cfgStrictness').value = cfg.strictness_preset || 'standard';
      el('cfgMaxRoll').value = cfg.max_roll_deg ?? 15;
      el('cfgMaxYaw').value = cfg.max_yaw_pct ?? 30;
      el('cfgEspEnabled').checked = cfg.esp32_enabled !== false;
      el('cfgEspHost').value = cfg.esp32_host ?? 'smartclassroom.local';
      el('cfgEspUser').value = cfg.esp32_user ?? 'admin';
      el('cfgEspPass').value = cfg.esp32_pass ?? 'admin123';
      el('cfgWebEnabled').checked = cfg.web_enabled !== false;
      el('cfgWebHost').value = cfg.web_host ?? 'webapp-smartclassroom.local';
      el('cfgWebPort').value = cfg.web_port ?? 8000;
      if (el('espWifiSsid')) el('espWifiSsid').value = '';
      if (el('espWifiPass')) el('espWifiPass').value = '';
      if (el('cfgRegManualMax')) el('cfgRegManualMax').value = cfg.reg_manual_max_minutes ?? 30;
      if (el('cfgRegManualIdle')) el('cfgRegManualIdle').value = cfg.reg_manual_idle_minutes ?? 5;
      regSchedules = Array.isArray(cfg.reg_schedules) ? cfg.reg_schedules.slice() : [];
      if (el('cfgRegDate') && !getDateInputIso('cfgRegDate')) {
        const nowLocal = new Date();
        const yyyy = nowLocal.getFullYear();
        const mm = String(nowLocal.getMonth() + 1).padStart(2, '0');
        const dd = String(nowLocal.getDate()).padStart(2, '0');
        setDateInputIso('cfgRegDate', `${yyyy}-${mm}-${dd}`);
      }
      renderRegSchedulesTable();
      if (data.reg_mode) renderRegistrationModeUi(data.reg_mode);
      await loadEsp32ConfigState();
    } catch (err) {
      setStatusMsg('settingsMsg', err.message, 'err');
    }
  }

  el('btnTestEsp32').addEventListener('click', async () => {
    el('btnTestEsp32').disabled = true;
    setStatusMsg('espTestMsg', 'Đang kiểm tra kết nối ESP32...', '');
    try {
      const res = await apiFetch('/api/settings/esp32-test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          host: el('cfgEspHost').value.trim(),
          user: el('cfgEspUser').value.trim(),
          password: el('cfgEspPass').value,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể kết nối tới ESP32.');
      setStatusMsg('espTestMsg', data.message || 'Kết nối ESP32 thành công.', 'ok');
    } catch (err) {
      setStatusMsg('espTestMsg', err.message, 'err');
    } finally {
      el('btnTestEsp32').disabled = false;
    }
  });

  el('btnSaveSettings').addEventListener('click', async () => {
    syncCurrentSessionFromInputs();
    el('btnSaveSettings').disabled = true;
    setStatusMsg('settingsMsg', 'Đang lưu cấu hình...', '');
    try {
      const camInVal = getCameraSourceValue('In', 'Camera Cửa');
      const camOutVal = getCameraSourceValue('Out', 'Camera Gắn Tường');
      const payload = {
        sessions: settingsSessions,
        settings: {
          use_ampm: el('cfgUseAmPm').checked,
          camera_in: camInVal,
          camera_out: camOutVal,
          face_threshold: Number(el('cfgFaceThreshold').value),
          verification_duration: Number(el('cfgVerifyDuration').value),
          verification_ratio: Number(el('cfgVerifyRatio').value),
          headcount_conf: Number(el('cfgHeadcountConf').value),
          anti_spoofing_enabled: el('cfgAntiSpoof').checked,
          spoof_threshold: Number(el('cfgSpoofThresh').value),
          min_face_size_pct: Number(el('cfgMinFaceSize').value),
          strictness_preset: el('cfgStrictness').value,
          max_roll_deg: Number(el('cfgMaxRoll').value),
          max_yaw_pct: Number(el('cfgMaxYaw').value),
          esp32_enabled: el('cfgEspEnabled').checked,
          esp32_host: el('cfgEspHost').value.trim(),
          esp32_user: el('cfgEspUser').value.trim(),
          esp32_pass: el('cfgEspPass').value,
          web_enabled: el('cfgWebEnabled').checked,
          web_host: el('cfgWebHost').value.trim(),
          web_port: Number(el('cfgWebPort').value),
          reg_manual_max_minutes: Number(el('cfgRegManualMax') ? el('cfgRegManualMax').value : 30),
          reg_manual_idle_minutes: Number(el('cfgRegManualIdle') ? el('cfgRegManualIdle').value : 5),
          reg_schedules: regSchedules,
        },
      };
      const res = await apiFetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lưu cấu hình thất bại.');
      settingsSessions = data.data.sessions || settingsSessions;
      renderSessionForm();
      setStatusMsg('settingsMsg', data.message || 'Đã lưu cấu hình thành công.', 'ok');
      await refreshDashboard();
      if (debugInitialized) await loadDebugState();
    } catch (err) {
      setStatusMsg('settingsMsg', err.message, 'err');
    } finally {
      el('btnSaveSettings').disabled = false;
    }
  });

  // ==================== TAB CHẾ ĐỘ DEBUG ====================

  function shiftTimeHHMMSS(hhmm, deltaMinutes) {
    const [h, m] = (hhmm || '07:30').split(':').map((x) => parseInt(x, 10) || 0);
    let total = (h * 60 + m + deltaMinutes + 1440) % 1440;
    const nh = String(Math.floor(total / 60)).padStart(2, '0');
    const nm = String(total % 60).padStart(2, '0');
    return `${nh}:${nm}:00`;
  }

  function renderQuickShiftButtons(sessions) {
    const wrap = el('dbgQuickShifts');
    const s = (sessions && sessions[0]) || {
      checkin_open: '06:30',
      class_start: '07:30',
      late_threshold: '07:45',
      checkin_cutoff: '08:15',
      early_threshold: '11:15',
      class_end: '11:30',
    };
    const milestones = [
      { label: `Mở cổng (${s.checkin_open})`, time: `${s.checkin_open}:00` },
      { label: `Bắt đầu (${s.class_start})`, time: `${s.class_start}:00` },
      { label: `Đúng giờ (${shiftTimeHHMMSS(s.late_threshold, -1).slice(0, 5)})`, time: shiftTimeHHMMSS(s.late_threshold, -1).slice(0, 5) + ':30' },
      { label: `Đi trễ (${shiftTimeHHMMSS(s.late_threshold, 1).slice(0, 5)})`, time: shiftTimeHHMMSS(s.late_threshold, 1) },
      { label: `Đóng cổng (${shiftTimeHHMMSS(s.checkin_cutoff, 1).slice(0, 5)})`, time: shiftTimeHHMMSS(s.checkin_cutoff, 1) },
      { label: `Về sớm (${shiftTimeHHMMSS(s.early_threshold, -1).slice(0, 5)})`, time: shiftTimeHHMMSS(s.early_threshold, -1) },
      { label: `Kết thúc (${s.class_end})`, time: `${s.class_end}:00` },
    ];
    wrap.innerHTML = milestones.map((m) => `
      <button type="button" class="btn btn-secondary btn-sm dbg-milestone-btn" data-time="${m.time}">${escapeHtml(m.label)}</button>
    `).join('');

    wrap.querySelectorAll('.dbg-milestone-btn').forEach((btn) => {
      btn.disabled = !debugActive;
      btn.addEventListener('click', () => updateDebugClock({ action: 'set', time: btn.dataset.time }));
    });
  }

  function applyDebugStateToUi(st) {
    if (!st) return;
    renderDebugToggleState(st.debug_active);
    el('chkDbgMultipleScans').checked = Boolean(st.allow_multiple_scans);
    el('chkDbgFreeze').checked = Boolean(st.frozen);
    setDateInputIso('dbgDateInput', st.virtual_date || '');
    el('dbgTimeInput').value = st.virtual_time || '';
    el('dbgClockReadout').textContent = st.virtual_display || '--';
    if (el('dbgRegDate') && !getDateInputIso('dbgRegDate') && st.virtual_date) {
      setDateInputIso('dbgRegDate', st.virtual_date);
    }
    dbgRegSchedules = Array.isArray(st.debug_reg_schedules) ? st.debug_reg_schedules.slice() : [];
    dbgRegController.render();
    if (st.debug_reg_manual) {
      dbgRegModeState = st.debug_reg_manual;
      const inpDbgMax = el('dbgRegManualMax');
      if (inpDbgMax && document.activeElement !== inpDbgMax) {
        inpDbgMax.value = st.debug_reg_manual.manual_max_minutes ?? 30;
      }
      const inpDbgIdle = el('dbgRegManualIdle');
      if (inpDbgIdle && document.activeElement !== inpDbgIdle) {
        inpDbgIdle.value = st.debug_reg_manual.manual_idle_minutes ?? 5;
      }
      syncManualRegToggleWidgets('dbgRegStatusBadge', 'btnDbgRegManualToggle', st.debug_reg_manual);
    }

    renderQuickShiftButtons(st.sessions || []);

    const sel = el('dbgStudentSelect');
    const prevVal = sel.value;
    const students = st.mock_students || [];
    if (!students.length) {
      sel.innerHTML = '<option value="">Chưa có sinh viên ảo</option>';
      el('btnDbgSimIn').disabled = true;
      el('btnDbgSimOut').disabled = true;
    } else {
      sel.innerHTML = students.map((s) => (
        `<option value="${s.id}">${escapeHtml(s.student_code)} - ${escapeHtml(s.full_name)} (${escapeHtml(s.class_name || '')})</option>`
      )).join('');
      if (prevVal && students.some((s) => String(s.id) === prevVal)) {
        sel.value = prevVal;
      }
      el('btnDbgSimIn').disabled = !st.debug_active;
      el('btnDbgSimOut').disabled = !st.debug_active;
    }
  }

  async function loadDebugState() {
    if (!permissions.can_debug) return;
    try {
      const res = await apiFetch('/api/debug/state', { cache: 'no-store' });
      if (!res.ok) throw new Error('Không thể tải trạng thái Debug.');
      const st = await res.json();
      applyDebugStateToUi(st);
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    }
  }

  async function updateDebugClock(body) {
    try {
      const res = await apiFetch('/api/debug/clock', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          date: getDateInputIso('dbgDateInput') || null,
          time: el('dbgTimeInput').value || null,
          frozen: el('chkDbgFreeze').checked,
          ...body,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi cập nhật giờ giả lập');
      applyDebugStateToUi(data.state);
      setStatusMsg('debugActionMsg', `Đồng hồ giả lập: ${data.state.virtual_display}`, 'ok');
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    }
  }

  el('btnToggleDebug').addEventListener('click', async () => {
    const targetState = !debugActive;
    el('btnToggleDebug').disabled = true;
    try {
      const res = await apiFetch('/api/debug/toggle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          enabled: targetState,
          date: getDateInputIso('dbgDateInput') || null,
          time: el('dbgTimeInput').value || null,
          frozen: el('chkDbgFreeze').checked,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể đổi Chế độ Debug');
      applyDebugStateToUi(data.state);
      setStatusMsg('debugActionMsg', '', '');
      await refreshDashboard();
      if (studentsInitialized) await loadStudents();
      if (reportInitialized) await loadReports();
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    } finally {
      el('btnToggleDebug').disabled = false;
    }
  });

  el('chkDbgMultipleScans').addEventListener('change', async () => {
    try {
      const res = await apiFetch('/api/debug/multiple-scans', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: el('chkDbgMultipleScans').checked }),
      });
      if (!res.ok) throw new Error('Không thể cập nhật tùy chọn quét nhiều lần.');
      setStatusMsg('debugActionMsg', 'Đã cập nhật tùy chọn quét nhiều lần trong một ca.', 'ok');
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    }
  });

  el('btnDbgApplyClock').addEventListener('click', () => updateDebugClock({ action: 'set' }));
  el('btnDbgSyncNow').addEventListener('click', () => updateDebugClock({ action: 'sync_now' }));
  document.querySelectorAll('.dbg-adj-btn').forEach((btn) => {
    btn.addEventListener('click', () => updateDebugClock({
      action: 'adjust',
      hours: Number(btn.dataset.hours || 0),
      minutes: Number(btn.dataset.minutes || 0),
    }));
  });

  el('btnDbgCreateMock').addEventListener('click', async () => {
    const classNames = el('dbgMockClasses').value
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const numPerClass = Number(el('dbgMockCount').value) || 3;
    try {
      const res = await apiFetch('/api/debug/mock/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ class_names: classNames, num_per_class: numPerClass }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi tạo dữ liệu ảo');
      applyDebugStateToUi(data.state);
      setStatusMsg('dbgMockMsg', `Đã tạo ${data.created_students} sinh viên ảo thuộc ${data.created_classes} lớp ảo.`, 'ok');
      await refreshDashboard();
      if (studentsInitialized) await loadStudents();
    } catch (err) {
      setStatusMsg('dbgMockMsg', err.message, 'err');
    }
  });

  el('btnDbgClearMock').addEventListener('click', async () => {
    try {
      const res = await apiFetch('/api/debug/mock/clear', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi xóa dữ liệu ảo');
      applyDebugStateToUi(data.state);
      setStatusMsg('dbgMockMsg', `Đã xóa ${data.deleted_students} sinh viên ảo và dữ liệu liên quan.`, 'ok');
      await refreshDashboard();
      if (studentsInitialized) await loadStudents();
    } catch (err) {
      setStatusMsg('dbgMockMsg', err.message, 'err');
    }
  });

  async function runSimulatedScan(gate) {
    const studentId = Number(el('dbgStudentSelect').value);
    if (!studentId) {
      setStatusMsg('debugActionMsg', 'Vui lòng tạo và chọn sinh viên ảo trước.', 'err');
      return;
    }
    try {
      const res = await apiFetch('/api/debug/simulate-scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ student_id: studentId, gate }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi giả lập quét');
      setStatusMsg('debugActionMsg', `${data.full_name}: ${data.status_label} (${data.message})`, data.ok ? 'ok' : 'err');
      await refreshDashboard();
      if (reportInitialized) await loadReports();
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    }
  }

  el('btnDbgSimIn').addEventListener('click', () => runSimulatedScan('IN'));
  el('btnDbgSimOut').addEventListener('click', () => runSimulatedScan('OUT'));
  el('btnDbgSimStranger').addEventListener('click', async () => {
    try {
      const res = await apiFetch('/api/debug/simulate-stranger', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi giả lập người lạ');
      setStatusMsg('debugActionMsg', `Đã kích hoạt cảnh báo người lạ lúc ${data.time_str}.`, 'ok');
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    }
  });

  el('btnDbgClearDate').addEventListener('click', async () => {
    try {
      const res = await apiFetch('/api/debug/clear-date', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi xóa điểm danh ngày giả lập');
      setStatusMsg('debugActionMsg', `Đã xóa ${data.deleted} bản ghi điểm danh ngày ${data.date}.`, 'ok');
      await refreshDashboard();
      if (reportInitialized) await loadReports();
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    }
  });

  el('btnClearDebug').addEventListener('click', async () => {
    el('btnClearDebug').disabled = true;
    try {
      const res = await apiFetch('/api/debug/clear', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Lỗi xóa dữ liệu Debug');
      setStatusMsg('debugActionMsg', `Đã xóa ${data.deleted} bản ghi điểm danh thử nghiệm.`, 'ok');
      await refreshDashboard();
      if (reportInitialized) await loadReports();
    } catch (err) {
      setStatusMsg('debugActionMsg', err.message, 'err');
    } finally {
      el('btnClearDebug').disabled = !debugActive;
    }
  });

  async function setEsp32Mode(automatic) {
    try {
      const res = await apiFetch('/api/esp32/mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ automatic }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể chuyển chế độ ESP32.');
      if (data.esp32) renderEsp32Tab(data.esp32, false);
      setStatusMsg('espActionMsg', data.message || 'Đã cập nhật chế độ ESP32.', 'ok');
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('espActionMsg', err.message, 'err');
    }
  }

  el('btnEspAuto').addEventListener('click', () => setEsp32Mode(true));
  el('btnEspManual').addEventListener('click', () => setEsp32Mode(false));

  [0, 1, 2].forEach((relayIdx) => {
    el(`btnEspRelay${relayIdx}`).addEventListener('click', async () => {
      const currentRelays = (esp32State && esp32State.r) || [false, false, false];
      const nextOn = !Boolean(currentRelays[relayIdx]);
      try {
        const res = await apiFetch('/api/esp32/relay', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ relay: relayIdx, on: nextOn }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể điều khiển thiết bị.');
        if (data.esp32) renderEsp32Tab(data.esp32, false);
        setStatusMsg('espActionMsg', data.message || 'Đã gửi lệnh điều khiển thiết bị.', 'ok');
        await refreshDashboard();
      } catch (err) {
        setStatusMsg('espActionMsg', err.message, 'err');
      }
    });
  });

  el('btnEspSaveThresholds').addEventListener('click', async () => {
    el('btnEspSaveThresholds').disabled = true;
    try {
      const res = await apiFetch('/api/esp32/thresholds', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          lon: Number(el('espLon').value),
          loff: Number(el('espLoff').value),
          fon: Number(el('espFon').value),
          foff: Number(el('espFoff').value),
          con: Number(el('espCon').value),
          coff: Number(el('espCoff').value),
          wait: Number(el('espWait').value),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể lưu ngưỡng ESP32.');
      if (data.esp32) renderEsp32ConfigControls(data.esp32, true);
      setStatusMsg('espConfigMsg', data.message || 'Đã lưu ngưỡng cảm biến vào ESP32.', 'ok');
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('espConfigMsg', err.message, 'err');
    } finally {
      el('btnEspSaveThresholds').disabled = false;
    }
  });

  el('btnEspSaveBuzzer').addEventListener('click', async () => {
    try {
      const res = await apiFetch('/api/esp32/buzzer', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          beep_attendance: el('chkEspBeepAtt').checked,
          beep_stranger: el('chkEspBeepStranger').checked,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể lưu cấu hình Buzzer.');
      if (data.esp32) renderEsp32ConfigControls(data.esp32, true);
      setStatusMsg('espConfigMsg', data.message || 'Đã lưu cấu hình Buzzer.', 'ok');
    } catch (err) {
      setStatusMsg('espConfigMsg', err.message, 'err');
    }
  });

  el('btnEspTestBeep').addEventListener('click', async () => {
    try {
      const res = await apiFetch('/api/esp32/beep', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ms: 150, times: 2 }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể kiểm tra Buzzer.');
      setStatusMsg('espActionMsg', data.message || 'Đã phát tiếng Buzzer thử nghiệm.', 'ok');
    } catch (err) {
      setStatusMsg('espActionMsg', err.message, 'err');
    }
  });

  el('chkEspWifiShowPass').addEventListener('change', () => {
    el('espWifiPass').type = el('chkEspWifiShowPass').checked ? 'text' : 'password';
  });

  el('btnEspSaveWifi').addEventListener('click', async () => {
    const ssid = el('espWifiSsid').value.trim();
    const password = el('espWifiPass').value;
    if (!ssid) {
      setStatusMsg('espWifiMsg', 'Tên Wi-Fi không được để trống.', 'err');
      return;
    }
    el('btnEspSaveWifi').disabled = true;
    setStatusMsg('espWifiMsg', 'Đang gửi cấu hình Wi-Fi xuống ESP32...', '');
    const payload = {
      ssid,
      password,
      host: el('cfgEspHost') ? el('cfgEspHost').value.trim() : null,
      user: el('cfgEspUser') ? el('cfgEspUser').value.trim() : null,
      password_http: el('cfgEspPass') ? el('cfgEspPass').value : null,
    };
    try {
      const res = await apiFetch('/api/esp32/wifi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể lưu Wi-Fi cho ESP32.');
      setStatusMsg('espWifiMsg', data.message || 'Đã gửi cấu hình Wi-Fi xuống ESP32.', 'ok');
    } catch (err) {
      setStatusMsg('espWifiMsg', err.message, 'err');
    } finally {
      el('btnEspSaveWifi').disabled = false;
    }
  });

  // ==================== CHẾ ĐỘ ĐĂNG KÝ SINH VIÊN ====================

  function regSchedKey(item) {
    return `${item.date}|${item.start_time}|${item.end_time}`;
  }

  function syncManualRegToggleWidgets(badgeId, btnId, reg) {
    const isActive = Boolean(reg && reg.active);
    const manualOn = Boolean(reg && reg.manual_active);
    const badge = el(badgeId);
    if (badge) {
      badge.textContent = isActive ? (reg.source_summary || 'Đang bật') : 'Đang tắt';
      badge.className = isActive ? 'meta-pill ok' : 'meta-pill';
    }
    const btn = el(btnId);
    if (btn) {
      btn.textContent = manualOn ? 'Tắt Đăng ký Thủ công' : 'Mở Đăng ký Thủ công';
      btn.classList.toggle('btn-danger-outline', manualOn);
      btn.classList.toggle('btn-secondary', !manualOn);
    }
  }

  function renderRegistrationModeUi(reg) {
    if (!reg) return;
    regModeState = reg;
    const isActive = Boolean(reg.active);

    const strip = el('regModeStrip');
    const detailTxt = el('dashRegDetailText');
    if (strip && detailTxt) {
      strip.classList.toggle('active', isActive);
      detailTxt.style.color = isActive ? '#15803d' : '#4b5563';
      if (isActive) {
        detailTxt.textContent = 'Vui lòng cho sinh viên đăng ký lần đầu trên trạm chính.';
      } else {
        detailTxt.textContent = `Lịch hẹn đăng ký tiếp theo: ${reg.next_text || 'Chưa có lịch hẹn tiếp theo'}`;
      }
    }

    if (reg.is_debug) {
      dbgRegModeState = reg;
      syncManualRegToggleWidgets('dbgRegStatusBadge', 'btnDbgRegManualToggle', reg);
    } else {
      mainRegModeState = reg;
      syncManualRegToggleWidgets('cfgRegStatusBadge', 'btnSettingsRegManualToggle', reg);
    }
  }

  function createRegScheduleController(cfg) {
    const selectedKeys = new Set();

    function syncSelectionUi() {
      const items = cfg.getList();
      const chkAll = el(cfg.chkAllId);
      const btnDel = el(cfg.btnDelSelectedId);
      const total = items.length;
      const checkedCount = items.filter((x) => selectedKeys.has(regSchedKey(x))).length;
      if (chkAll) {
        chkAll.checked = total > 0 && checkedCount === total;
        chkAll.indeterminate = checkedCount > 0 && checkedCount < total;
      }
      if (btnDel) {
        btnDel.disabled = !cfg.canDelete() || checkedCount === 0;
      }
    }

    async function persist(nextSchedules, successMsg) {
      try {
        const res = await apiFetch(cfg.endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ schedules: nextSchedules }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể lưu lịch hẹn.');
        const savedList = cfg.extractSavedList(data, nextSchedules);
        cfg.setList(savedList);
        render();
        if (data.state && cfg.onDebugState) {
          cfg.onDebugState(data.state);
        }
        if (data.registration_mode) {
          renderRegistrationModeUi(data.registration_mode);
        }
        setStatusMsg(cfg.msgId, successMsg || data.message || 'Đã lưu lịch hẹn.', 'ok');
        await refreshDashboard();
        return true;
      } catch (err) {
        setStatusMsg(cfg.msgId, err.message, 'err');
        return false;
      }
    }

    function render() {
      const tbody = el(cfg.tbodyId);
      if (!tbody) return;
      const items = cfg.getList();
      items.sort((a, b) => {
        const ka = `${a.date}|${a.start_time}|${a.end_time}`;
        const kb = `${b.date}|${b.start_time}|${b.end_time}`;
        return ka.localeCompare(kb);
      });
      const validKeys = new Set(items.map(regSchedKey));
      selectedKeys.forEach((k) => {
        if (!validKeys.has(k)) selectedKeys.delete(k);
      });

      if (!items.length) {
        tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">${escapeHtml(cfg.emptyText)}</td></tr>`;
        syncSelectionUi();
        return;
      }
      const disabledAttr = cfg.canDelete() ? '' : 'disabled';
      tbody.innerHTML = items.map((item, idx) => {
        const parts = String(item.date || '').split('-');
        const dLabel = parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0]}` : item.date;
        const key = regSchedKey(item);
        const checkedAttr = selectedKeys.has(key) ? 'checked' : '';
        return `
          <tr>
            <td class="text-center chk-col">
              <input type="checkbox" class="reg-sched-row-chk" data-key="${escapeHtml(key)}" ${checkedAttr} ${disabledAttr} aria-label="Chọn lịch hẹn">
            </td>
            <td>${escapeHtml(dLabel)}</td>
            <td>${escapeHtml(item.start_time)}</td>
            <td>${escapeHtml(item.end_time)}</td>
            <td>${escapeHtml(item.note || '')}</td>
            <td class="text-center">
              <button type="button" class="btn btn-sm btn-danger-outline btn-del-reg-sched" data-idx="${idx}" ${disabledAttr}>Xóa</button>
            </td>
          </tr>
        `;
      }).join('');
      tbody.querySelectorAll('.reg-sched-row-chk').forEach((chk) => {
        chk.addEventListener('change', () => {
          const k = chk.dataset.key;
          if (chk.checked) {
            selectedKeys.add(k);
          } else {
            selectedKeys.delete(k);
          }
          syncSelectionUi();
        });
      });
      tbody.querySelectorAll('.btn-del-reg-sched').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const idx = parseInt(btn.dataset.idx, 10);
          const curItems = cfg.getList();
          if (!Number.isNaN(idx) && idx >= 0 && idx < curItems.length) {
            const removed = curItems[idx];
            const next = curItems.filter((_, i) => i !== idx);
            selectedKeys.delete(regSchedKey(removed));
            await persist(next, cfg.deleteOneMsg);
          }
        });
      });
      syncSelectionUi();
    }

    if (el(cfg.chkAllId)) {
      el(cfg.chkAllId).addEventListener('change', () => {
        const checkAll = el(cfg.chkAllId).checked;
        selectedKeys.clear();
        if (checkAll) {
          cfg.getList().forEach((x) => selectedKeys.add(regSchedKey(x)));
        }
        render();
      });
    }

    if (el(cfg.btnDelSelectedId)) {
      el(cfg.btnDelSelectedId).addEventListener('click', async () => {
        if (!selectedKeys.size) return;
        const next = cfg.getList().filter((x) => !selectedKeys.has(regSchedKey(x)));
        selectedKeys.clear();
        await persist(next, cfg.deleteSelectedMsg);
      });
    }

    if (el(cfg.btnAddId)) {
      el(cfg.btnAddId).addEventListener('click', async () => {
        const rawDateText = (el(cfg.dateId) && el(cfg.dateId).value || '').trim();
        const d = rawDateText ? dmyToIso(rawDateText) : '';
        const s = (el(cfg.startId).value || '').trim();
        const e = (el(cfg.endId).value || '').trim();
        const note = (el(cfg.noteId).value || '').trim();
        if (!d) {
          setStatusMsg(cfg.msgId, 'Ngày không hợp lệ. Vui lòng nhập hoặc chọn ngày dạng DD/MM/YYYY.', 'err');
          return;
        }
        if (!s || !e) {
          setStatusMsg(cfg.msgId, 'Vui lòng nhập đầy đủ Ngày, Từ giờ và Đến giờ.', 'err');
          return;
        }
        if (s >= e) {
          setStatusMsg(cfg.msgId, 'Giờ kết thúc phải muộn hơn giờ bắt đầu.', 'err');
          return;
        }
        if (cfg.disallowPast) {
          const curDt = new Date();
          const curIso = `${curDt.getFullYear()}-${String(curDt.getMonth() + 1).padStart(2, '0')}-${String(curDt.getDate()).padStart(2, '0')}`;
          const curHm = `${String(curDt.getHours()).padStart(2, '0')}:${String(curDt.getMinutes()).padStart(2, '0')}`;
          if (d < curIso) {
            setStatusMsg(cfg.msgId, 'Không thể thêm lịch hẹn cho ngày trong quá khứ.', 'err');
            return;
          }
          if (d === curIso && e <= curHm) {
            setStatusMsg(cfg.msgId, 'Không thể thêm lịch hẹn vì khung giờ hôm nay đã kết thúc.', 'err');
            return;
          }
        }
        const curItems = cfg.getList();
        const dup = curItems.some((x) => x.date === d && x.start_time === s && x.end_time === e);
        if (dup) {
          setStatusMsg(cfg.msgId, 'Khung lịch hẹn này đã tồn tại.', 'err');
          return;
        }
        const next = curItems.concat([{ date: d, start_time: s, end_time: e, note }]);
        const ok = await persist(next, cfg.addMsg);
        if (ok && el(cfg.noteId)) {
          el(cfg.noteId).value = '';
        }
      });
    }

    return { render, persist };
  }

  const mainRegController = createRegScheduleController({
    endpoint: '/api/registration-mode/schedules',
    tbodyId: 'cfgRegScheduleBody',
    chkAllId: 'chkRegSchedSelectAll',
    btnDelSelectedId: 'btnDelSelectedRegSchedules',
    btnAddId: 'btnAddRegSchedule',
    dateId: 'cfgRegDate',
    startId: 'cfgRegStart',
    endId: 'cfgRegEnd',
    noteId: 'cfgRegNote',
    msgId: 'regSchedMsg',
    disallowPast: true,
    canDelete: () => true,
    getList: () => regSchedules,
    setList: (v) => { regSchedules = v; },
    extractSavedList: (data, fallback) => (
      (data.registration_mode && Array.isArray(data.registration_mode.schedules) && !data.registration_mode.is_debug)
        ? data.registration_mode.schedules.slice()
        : fallback.slice()
    ),
    emptyText: 'Chưa có lịch hẹn nào.',
    addMsg: 'Đã thêm lịch hẹn và đồng bộ.',
    deleteOneMsg: 'Đã xóa lịch hẹn và đồng bộ.',
    deleteSelectedMsg: 'Đã xóa các lịch hẹn đã chọn và đồng bộ.',
  });

  const dbgRegController = createRegScheduleController({
    endpoint: '/api/debug/reg-schedules',
    tbodyId: 'dbgRegScheduleBody',
    chkAllId: 'chkDbgRegSelectAll',
    btnDelSelectedId: 'btnDelSelectedDbgRegSchedules',
    btnAddId: 'btnAddDbgRegSchedule',
    dateId: 'dbgRegDate',
    startId: 'dbgRegStart',
    endId: 'dbgRegEnd',
    noteId: 'dbgRegNote',
    msgId: 'dbgRegSchedMsg',
    disallowPast: false,
    canDelete: () => debugActive,
    getList: () => dbgRegSchedules,
    setList: (v) => { dbgRegSchedules = v; },
    extractSavedList: (data, fallback) => (
      (data.state && Array.isArray(data.state.debug_reg_schedules))
        ? data.state.debug_reg_schedules.slice()
        : ((data.registration_mode && Array.isArray(data.registration_mode.schedules))
          ? data.registration_mode.schedules.slice()
          : fallback.slice())
    ),
    onDebugState: (st) => {
      dbgRegSchedules = Array.isArray(st.debug_reg_schedules) ? st.debug_reg_schedules.slice() : dbgRegSchedules;
    },
    emptyText: 'Chưa có lịch giả lập nào.',
    addMsg: 'Đã thêm lịch giả lập và đồng bộ.',
    deleteOneMsg: 'Đã xóa lịch giả lập và đồng bộ.',
    deleteSelectedMsg: 'Đã xóa các lịch giả lập đã chọn và đồng bộ.',
  });

  function renderRegSchedulesTable() {
    mainRegController.render();
  }

  async function toggleManualRegMode(msgTargetId, btnEl) {
    if (!btnEl) return;
    const nextEnabled = !(mainRegModeState && mainRegModeState.manual_active);
    btnEl.disabled = true;
    setStatusMsg(msgTargetId, 'Đang cập nhật...', '');
    try {
      const res = await apiFetch('/api/registration-mode/manual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể cập nhật Chế độ Đăng ký Thủ công.');
      if (data.registration_mode) {
        mainRegModeState = data.registration_mode;
        syncManualRegToggleWidgets('cfgRegStatusBadge', 'btnSettingsRegManualToggle', data.registration_mode);
        if (!debugActive) renderRegistrationModeUi(data.registration_mode);
      }
      setStatusMsg(msgTargetId, data.message || 'Đã cập nhật Chế độ Đăng ký.', 'ok');
      await refreshDashboard();
    } catch (err) {
      setStatusMsg(msgTargetId, err.message, 'err');
    } finally {
      btnEl.disabled = false;
    }
  }

  async function submitDebugManualRegUpdate(toggleEnabled) {
    if (!debugActive) return;
    const btnEl = el('btnDbgRegManualToggle');
    const maxMins = Math.max(0, Math.min(1440, Number(el('dbgRegManualMax') ? el('dbgRegManualMax').value : 30) || 0));
    const idleMins = Math.max(0, Math.min(1440, Number(el('dbgRegManualIdle') ? el('dbgRegManualIdle').value : 5) || 0));
    const body = { max_minutes: maxMins, idle_minutes: idleMins };
    if (toggleEnabled) {
      body.enabled = !(dbgRegModeState && dbgRegModeState.manual_active);
    }
    if (btnEl) btnEl.disabled = true;
    setStatusMsg('dbgRegManualMsg', 'Đang cập nhật...', '');
    try {
      const res = await apiFetch('/api/debug/reg-manual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể cập nhật Chế độ Đăng ký Thủ công giả lập.');
      if (data.state) applyDebugStateToUi(data.state);
      if (data.registration_mode) renderRegistrationModeUi(data.registration_mode);
      setStatusMsg('dbgRegManualMsg', data.message || 'Đã cập nhật.', 'ok');
      await refreshDashboard();
    } catch (err) {
      setStatusMsg('dbgRegManualMsg', err.message, 'err');
    } finally {
      if (btnEl) btnEl.disabled = !debugActive;
    }
  }

  if (el('btnSettingsRegManualToggle')) {
    el('btnSettingsRegManualToggle').addEventListener('click', () => {
      toggleManualRegMode('regManualCfgMsg', el('btnSettingsRegManualToggle'));
    });
  }

  if (el('btnDbgRegManualToggle')) {
    el('btnDbgRegManualToggle').addEventListener('click', () => {
      submitDebugManualRegUpdate(true);
    });
  }
  ['dbgRegManualMax', 'dbgRegManualIdle'].forEach((inpId) => {
    if (el(inpId)) {
      el(inpId).addEventListener('change', () => {
        submitDebugManualRegUpdate(false);
      });
    }
  });

  // Tab Thông tin Người Quản trị
  function closeProfModals() {
    if (el('profModalBackdrop')) el('profModalBackdrop').classList.add('hidden');
    ['profAddUserCard', 'profAssignClassesCard', 'profPromptCard', 'stuManageClassesCard'].forEach((cid) => {
      if (el(cid)) el(cid).classList.add('hidden');
    });
    promptModalHandler = null;
    assignModalTarget = null;
  }

  function openProfModal(cardId) {
    if (!el('profModalBackdrop')) return;
    ['profAddUserCard', 'profAssignClassesCard', 'profPromptCard', 'stuManageClassesCard'].forEach((cid) => {
      if (el(cid)) el(cid).classList.toggle('hidden', cid !== cardId);
    });
    el('profModalBackdrop').classList.remove('hidden');
  }

  if (el('profModalBackdrop')) {
    el('profModalBackdrop').addEventListener('click', (ev) => {
      if (ev.target === el('profModalBackdrop')) {
        closeProfModals();
      }
    });
  }

  function renderProfileDetails(profile) {
    if (!profile) return;
    profileData = profile;
    if (currentUser) {
      currentUser.username = profile.username;
      currentUser.full_name = profile.full_name;
    }
    if (el('userFullName')) {
      el('userFullName').textContent = profile.full_name || profile.username;
    }
    if (el('userRoleLabel')) {
      el('userRoleLabel').textContent = profile.role_label || profile.role;
    }
    if (el('profUsername')) {
      el('profUsername').value = profile.username || '';
      el('profUsername').readOnly = !profile.can_edit_username;
      el('profUsername').disabled = !profile.can_edit_username;
    }
    if (el('profFullName')) el('profFullName').value = profile.full_name || '';
    if (el('profRoleLabel')) el('profRoleLabel').textContent = profile.role_label || profile.role || '--';
    if (el('profClassScope')) el('profClassScope').textContent = profile.class_scope || '--';
    if (el('profCreatedAt')) el('profCreatedAt').textContent = profile.created_at_fmt || '-';
    if (el('profLastLogin')) el('profLastLogin').textContent = profile.last_login_fmt || '-';

    const avatarImg = el('profAvatarImg');
    const avatarFallback = el('profAvatarFallback');
    const initialsSrc = String(profile.full_name || profile.username || '?').trim();
    const fallbackChar = initialsSrc ? initialsSrc.charAt(0).toUpperCase() : '?';
    if (avatarFallback) avatarFallback.textContent = fallbackChar;
    if (profile.has_avatar && profile.avatar_url && avatarImg) {
      avatarImg.src = profile.avatar_url;
      avatarImg.classList.remove('hidden');
      if (avatarFallback) avatarFallback.classList.add('hidden');
    } else if (avatarImg) {
      avatarImg.removeAttribute('src');
      avatarImg.classList.add('hidden');
      if (avatarFallback) avatarFallback.classList.remove('hidden');
    }
    if (el('btnProfClearAvatar')) {
      el('btnProfClearAvatar').disabled = !profile.has_avatar;
    }
  }

  function getSelectedAdminUsers() {
    return adminUsersCache.filter((u) => selectedAdminUserIds.has(Number(u.id)));
  }

  function updateAdminActionButtons() {
    const selectedList = getSelectedAdminUsers();
    const visibleIds = adminUsersCache.map((u) => Number(u.id));
    if (el('chkAdminUsersSelectAll')) {
      el('chkAdminUsersSelectAll').checked =
        visibleIds.length > 0 && visibleIds.every((id) => selectedAdminUserIds.has(id));
    }
    const single = selectedList.length === 1 ? selectedList[0] : null;
    if (el('btnAdminAssignClasses')) {
      el('btnAdminAssignClasses').disabled = !single || single.role !== 'teacher';
    }
    if (el('btnAdminRenameUser')) {
      el('btnAdminRenameUser').disabled = !single || single.is_root;
    }
    if (el('btnAdminResetPwd')) {
      el('btnAdminResetPwd').disabled = !single;
    }

    const toggleableList = selectedList.filter((u) => {
      const isSelf = Boolean(currentUser && Number(u.id) === Number(currentUser.id));
      return !isSelf && (!u.is_root || u.is_temp_locked);
    });
    const toggleBtn = el('btnAdminToggleActive');
    if (toggleBtn) {
      if (!selectedList.length) {
        toggleBtn.textContent = 'Khóa / Mở khóa';
        toggleBtn.disabled = true;
      } else if (selectedList.length === 1) {
        const u = selectedList[0];
        const isSelf = Boolean(currentUser && Number(u.id) === Number(currentUser.id));
        const locked = !u.is_active || u.is_temp_locked;
        toggleBtn.textContent = locked ? 'Mở khóa' : 'Khóa tài khoản';
        toggleBtn.disabled = isSelf || (u.is_root && !u.is_temp_locked);
      } else {
        toggleBtn.textContent = `Khóa / Mở khóa ${selectedList.length} người`;
        toggleBtn.disabled = toggleableList.length === 0;
      }
    }

    const deletableList = selectedList.filter((u) => {
      const isSelf = Boolean(currentUser && Number(u.id) === Number(currentUser.id));
      return !isSelf && !u.is_root;
    });
    const delBtn = el('btnAdminDeleteUser');
    if (delBtn) {
      delBtn.disabled = deletableList.length === 0;
      delBtn.textContent =
        deletableList.length > 1 ? `Xóa ${deletableList.length} tài khoản` : 'Xóa tài khoản';
    }
  }

  function renderAdminUsersTable() {
    const tbody = el('profAdminUsersBody');
    if (!tbody) return;
    const validIds = new Set(adminUsersCache.map((u) => Number(u.id)));
    selectedAdminUserIds.forEach((id) => {
      if (!validIds.has(id)) selectedAdminUserIds.delete(id);
    });
    if (!adminUsersCache.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="empty-cell">Chưa có tài khoản quản trị nào.</td></tr>';
      updateAdminActionButtons();
      return;
    }
    tbody.innerHTML = adminUsersCache.map((u) => {
      const checked = selectedAdminUserIds.has(Number(u.id)) ? 'checked' : '';
      const stColor = u.status_tone === 'red' ? '#dc2626' : u.status_tone === 'amber' ? '#d97706' : '#16a34a';
      return `<tr data-uid="${u.id}">
        <td class="text-center chk-col"><input type="checkbox" class="row-chk admin-usr-chk" value="${u.id}" ${checked}></td>
        <td class="text-center">${u.id}</td>
        <td>${escapeHtml(u.username)}</td>
        <td>${escapeHtml(u.full_name)}</td>
        <td class="text-center">${escapeHtml(u.role_label)}</td>
        <td>${escapeHtml(u.classes_display)}</td>
        <td class="text-center" style="font-weight:700;color:${stColor}">${escapeHtml(u.status_text)}</td>
        <td class="text-center">${escapeHtml(u.last_login_fmt || '-')}</td>
      </tr>`;
    }).join('');

    tbody.querySelectorAll('.admin-usr-chk').forEach((chk) => {
      chk.addEventListener('change', () => {
        const id = Number(chk.value);
        if (chk.checked) selectedAdminUserIds.add(id);
        else selectedAdminUserIds.delete(id);
        updateAdminActionButtons();
      });
    });
    updateAdminActionButtons();
  }

  if (el('chkAdminUsersSelectAll')) {
    el('chkAdminUsersSelectAll').addEventListener('change', () => {
      const checkAll = el('chkAdminUsersSelectAll').checked;
      selectedAdminUserIds.clear();
      if (checkAll) {
        adminUsersCache.forEach((u) => selectedAdminUserIds.add(Number(u.id)));
      }
      renderAdminUsersTable();
    });
  }

  function renderTeachersTable() {
    const tbody = el('profTeachersBody');
    if (!tbody) return;
    if (!teachersCache.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Chưa có tài khoản Giáo viên nào.</td></tr>';
      if (el('btnMgrAssignClasses')) el('btnMgrAssignClasses').disabled = true;
      return;
    }
    if (selectedTeacherId !== null && !teachersCache.some((t) => t.id === selectedTeacherId)) {
      selectedTeacherId = null;
    }
    tbody.innerHTML = teachersCache.map((t) => {
      const selCls = t.id === selectedTeacherId ? 'selectable-row selected-row' : 'selectable-row';
      return `<tr class="${selCls}" data-tid="${t.id}">
        <td class="text-center">${t.id}</td>
        <td>${escapeHtml(t.username)}</td>
        <td>${escapeHtml(t.full_name)}</td>
        <td>${escapeHtml(t.classes_display)}</td>
      </tr>`;
    }).join('');

    tbody.querySelectorAll('tr[data-tid]').forEach((tr) => {
      tr.addEventListener('click', () => {
        selectedTeacherId = Number(tr.dataset.tid);
        renderTeachersTable();
      });
    });
    if (el('btnMgrAssignClasses')) {
      el('btnMgrAssignClasses').disabled = selectedTeacherId === null;
    }
  }

  function renderAuditLogsTable(logs) {
    const tbody = el('profAuditLogsBody');
    if (!tbody) return;
    if (!logs || !logs.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Chưa có nhật ký quản trị nào.</td></tr>';
      return;
    }
    tbody.innerHTML = logs.map((l) => `<tr>
      <td class="text-center">${escapeHtml(l.timestamp_fmt || '-')}</td>
      <td class="text-center">${escapeHtml(l.username || '-')}</td>
      <td class="text-center">${escapeHtml(l.action_label || l.action || '-')}</td>
      <td class="wrap-cell">${escapeHtml(l.details || '-')}</td>
    </tr>`).join('');
  }

  async function loadAdminUsersAndTeachers() {
    if (!permissions.can_manage_users && !permissions.can_assign_teachers) return;
    const res = await apiFetch('/api/admin/users', { cache: 'no-store' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Không thể tải danh sách tài khoản.');
    availableAdminClasses = data.available_classes || [];
    adminUsersCache = data.users || [];
    teachersCache = data.teachers || [];
    if (permissions.can_manage_users) renderAdminUsersTable();
    if (permissions.can_assign_teachers) renderTeachersTable();
  }

  async function loadAdminAuditLogs() {
    if (!permissions.can_manage_users) return;
    const res = await apiFetch('/api/admin/audit-logs?limit=100', { cache: 'no-store' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Không thể tải nhật ký quản trị.');
    renderAuditLogsTable(data.logs || []);
  }

  async function loadProfileTab() {
    try {
      const res = await apiFetch('/api/profile', { cache: 'no-store' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Không thể tải hồ sơ người dùng.');
      renderProfileDetails(data.profile);
      if (permissions.can_manage_users || permissions.can_assign_teachers) {
        await loadAdminUsersAndTeachers();
      }
      if (permissions.can_manage_users) {
        await loadAdminAuditLogs();
      }
    } catch (err) {
      setStatusMsg('profProfileMsg', err.message, 'err');
    }
  }

  if (el('chkProfShowPwd')) {
    el('chkProfShowPwd').addEventListener('change', (ev) => {
      const inpType = ev.target.checked ? 'text' : 'password';
      ['profOldPwd', 'profNewPwd', 'profConfirmPwd'].forEach((id) => {
        if (el(id)) el(id).type = inpType;
      });
    });
  }

  if (el('btnSaveProfile')) {
    el('btnSaveProfile').addEventListener('click', async () => {
      const fullName = el('profFullName') ? el('profFullName').value.trim() : '';
      const username = el('profUsername') ? el('profUsername').value.trim() : '';
      if (!fullName) {
        setStatusMsg('profProfileMsg', 'Họ và tên không được để trống.', 'err');
        return;
      }
      el('btnSaveProfile').disabled = true;
      setStatusMsg('profProfileMsg', 'Đang lưu hồ sơ...', '');
      try {
        const res = await apiFetch('/api/profile', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ full_name: fullName, username }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể lưu hồ sơ.');
        if (data.profile) renderProfileDetails(data.profile);
        setStatusMsg('profProfileMsg', data.message || 'Cập nhật hồ sơ thành công.', 'ok');
        if (permissions.can_manage_users || permissions.can_assign_teachers) {
          await loadAdminUsersAndTeachers();
        }
        if (permissions.can_manage_users) await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profProfileMsg', err.message, 'err');
      } finally {
        el('btnSaveProfile').disabled = false;
      }
    });
  }

  if (el('btnUpdateProfilePwd')) {
    el('btnUpdateProfilePwd').addEventListener('click', async () => {
      const oldPassword = el('profOldPwd') ? el('profOldPwd').value : '';
      const newPassword = el('profNewPwd') ? el('profNewPwd').value : '';
      const confirmPassword = el('profConfirmPwd') ? el('profConfirmPwd').value : '';
      if (!oldPassword || !newPassword || !confirmPassword) {
        setStatusMsg('profPwdMsg', 'Vui lòng nhập đầy đủ các trường mật khẩu.', 'err');
        return;
      }
      if (newPassword.length < 6) {
        setStatusMsg('profPwdMsg', 'Mật khẩu mới phải có tối thiểu 6 ký tự.', 'err');
        return;
      }
      if (newPassword !== confirmPassword) {
        setStatusMsg('profPwdMsg', 'Mật khẩu xác nhận không khớp.', 'err');
        return;
      }
      el('btnUpdateProfilePwd').disabled = true;
      setStatusMsg('profPwdMsg', 'Đang cập nhật mật khẩu...', '');
      try {
        const res = await apiFetch('/api/profile/password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            old_password: oldPassword,
            new_password: newPassword,
            confirm_password: confirmPassword,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể đổi mật khẩu.');
        el('profOldPwd').value = '';
        el('profNewPwd').value = '';
        el('profConfirmPwd').value = '';
        setStatusMsg('profPwdMsg', data.message || 'Đã cập nhật mật khẩu mới thành công.', 'ok');
        if (permissions.can_manage_users) await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profPwdMsg', err.message, 'err');
      } finally {
        el('btnUpdateProfilePwd').disabled = false;
      }
    });
  }

  if (el('btnProfChooseAvatar') && el('profAvatarFile')) {
    el('btnProfChooseAvatar').addEventListener('click', () => {
      el('profAvatarFile').value = '';
      el('profAvatarFile').click();
    });
    el('profAvatarFile').addEventListener('change', async (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('file', file);
      setStatusMsg('profAvatarMsg', 'Đang tải ảnh lên...', '');
      try {
        const res = await apiFetch('/api/profile/avatar', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể cập nhật ảnh đại diện.');
        if (data.profile) renderProfileDetails(data.profile);
        setStatusMsg('profAvatarMsg', data.message || 'Đã cập nhật ảnh đại diện.', 'ok');
      } catch (err) {
        setStatusMsg('profAvatarMsg', err.message, 'err');
      }
    });
  }

  if (el('btnProfWebcamAvatar')) {
    el('btnProfWebcamAvatar').addEventListener('click', async () => {
      el('btnProfWebcamAvatar').disabled = true;
      setStatusMsg('profAvatarMsg', 'Đang chụp ảnh từ Camera...', '');
      try {
        const res = await apiFetch('/api/profile/avatar/webcam', { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể chụp ảnh từ Camera.');
        if (data.profile) renderProfileDetails(data.profile);
        setStatusMsg('profAvatarMsg', data.message || 'Đã cập nhật ảnh đại diện từ Camera.', 'ok');
      } catch (err) {
        setStatusMsg('profAvatarMsg', err.message, 'err');
      } finally {
        el('btnProfWebcamAvatar').disabled = false;
      }
    });
  }

  if (el('btnProfClearAvatar')) {
    el('btnProfClearAvatar').addEventListener('click', async () => {
      el('btnProfClearAvatar').disabled = true;
      setStatusMsg('profAvatarMsg', 'Đang xóa ảnh...', '');
      try {
        const res = await apiFetch('/api/profile/avatar', { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể xóa ảnh đại diện.');
        if (data.profile) renderProfileDetails(data.profile);
        setStatusMsg('profAvatarMsg', data.message || 'Đã xóa ảnh đại diện.', 'ok');
      } catch (err) {
        setStatusMsg('profAvatarMsg', err.message, 'err');
      }
    });
  }

  function openAssignClassesModal(userObj, statusTargetId) {
    if (!userObj) return;
    assignModalTarget = { user: userObj, statusTargetId };
    if (el('profAssignTargetLabel')) {
      el('profAssignTargetLabel').textContent = `Giáo viên: ${userObj.full_name} - @${userObj.username}`;
    }
    const listBox = el('profAssignClassList');
    if (listBox) {
      if (!availableAdminClasses.length) {
        listBox.innerHTML = '<div class="muted">Chưa có lớp học nào trong hệ thống.</div>';
      } else {
        const currentSet = new Set(userObj.classes || []);
        listBox.innerHTML = availableAdminClasses.map((clsName) => {
          const checked = currentSet.has(clsName) ? 'checked' : '';
          return `<label class="checkbox-inline" style="padding: 2px 0;">
            <input type="checkbox" class="assign-cls-chk" value="${escapeHtml(clsName)}" ${checked}>
            <span>${escapeHtml(clsName)}</span>
          </label>`;
        }).join('');
      }
    }
    setStatusMsg('profAssignMsg', '', '');
    openProfModal('profAssignClassesCard');
  }

  if (el('btnAssignCancel')) el('btnAssignCancel').addEventListener('click', closeProfModals);
  if (el('btnAssignSubmit')) {
    el('btnAssignSubmit').addEventListener('click', async () => {
      if (!assignModalTarget || !assignModalTarget.user) return;
      const uid = assignModalTarget.user.id;
      const msgTarget = assignModalTarget.statusTargetId || 'profUsersMsg';
      const checked = Array.from(document.querySelectorAll('#profAssignClassList .assign-cls-chk:checked'))
        .map((node) => node.value);
      el('btnAssignSubmit').disabled = true;
      setStatusMsg('profAssignMsg', 'Đang lưu phân công...', '');
      try {
        const res = await apiFetch(`/api/admin/users/${uid}/classes`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ class_names: checked }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể lưu phân công lớp.');
        closeProfModals();
        setStatusMsg(msgTarget, data.message || 'Đã lưu phân công lớp.', 'ok');
        await loadAdminUsersAndTeachers();
        if (permissions.can_manage_users) await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profAssignMsg', err.message, 'err');
      } finally {
        el('btnAssignSubmit').disabled = false;
      }
    });
  }

  if (el('btnMgrAssignClasses')) {
    el('btnMgrAssignClasses').addEventListener('click', () => {
      const teacher = teachersCache.find((t) => t.id === selectedTeacherId);
      if (teacher) openAssignClassesModal(teacher, 'profTeachersMsg');
    });
  }
  if (el('btnMgrRefreshTeachers')) {
    el('btnMgrRefreshTeachers').addEventListener('click', async () => {
      try {
        await loadAdminUsersAndTeachers();
        setStatusMsg('profTeachersMsg', 'Đã làm mới danh sách giáo viên.', 'ok');
      } catch (err) {
        setStatusMsg('profTeachersMsg', err.message, 'err');
      }
    });
  }

  if (el('btnAdminAddUser')) {
    el('btnAdminAddUser').addEventListener('click', () => {
      if (el('addUsrUsername')) el('addUsrUsername').value = '';
      if (el('addUsrFullName')) el('addUsrFullName').value = '';
      if (el('addUsrRole')) el('addUsrRole').value = 'manager';
      if (el('addUsrPwd')) el('addUsrPwd').value = '';
      if (el('addUsrConfirm')) el('addUsrConfirm').value = '';
      setStatusMsg('profAddUserMsg', '', '');
      openProfModal('profAddUserCard');
    });
  }
  if (el('btnAddUsrCancel')) el('btnAddUsrCancel').addEventListener('click', closeProfModals);
  if (el('btnAddUsrSubmit')) {
    el('btnAddUsrSubmit').addEventListener('click', async () => {
      const username = el('addUsrUsername') ? el('addUsrUsername').value.trim() : '';
      const fullName = el('addUsrFullName') ? el('addUsrFullName').value.trim() : '';
      const role = el('addUsrRole') ? el('addUsrRole').value : 'manager';
      const password = el('addUsrPwd') ? el('addUsrPwd').value : '';
      const confirm = el('addUsrConfirm') ? el('addUsrConfirm').value : '';
      if (!username || !fullName || !password) {
        setStatusMsg('profAddUserMsg', 'Vui lòng điền đầy đủ thông tin.', 'err');
        return;
      }
      if (password.length < 6) {
        setStatusMsg('profAddUserMsg', 'Mật khẩu phải có tối thiểu 6 ký tự.', 'err');
        return;
      }
      if (password !== confirm) {
        setStatusMsg('profAddUserMsg', 'Mật khẩu xác nhận không khớp.', 'err');
        return;
      }
      el('btnAddUsrSubmit').disabled = true;
      setStatusMsg('profAddUserMsg', 'Đang tạo tài khoản...', '');
      try {
        const res = await apiFetch('/api/admin/users', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username, full_name: fullName, password, role }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể tạo tài khoản.');
        closeProfModals();
        setStatusMsg('profUsersMsg', data.message || 'Tạo tài khoản mới thành công.', 'ok');
        await loadAdminUsersAndTeachers();
        await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profAddUserMsg', err.message, 'err');
      } finally {
        el('btnAddUsrSubmit').disabled = false;
      }
    });
  }

  if (el('btnAdminAssignClasses')) {
    el('btnAdminAssignClasses').addEventListener('click', () => {
      const selectedList = getSelectedAdminUsers();
      const userObj = selectedList.length === 1 ? selectedList[0] : null;
      if (userObj && userObj.role === 'teacher') {
        openAssignClassesModal(userObj, 'profUsersMsg');
      }
    });
  }

  if (el('btnProfPromptCancel')) el('btnProfPromptCancel').addEventListener('click', closeProfModals);
  if (el('btnProfPromptSubmit')) {
    el('btnProfPromptSubmit').addEventListener('click', async () => {
      if (typeof promptModalHandler === 'function') {
        await promptModalHandler();
      }
    });
  }

  if (el('btnAdminRenameUser')) {
    el('btnAdminRenameUser').addEventListener('click', () => {
      const selectedList = getSelectedAdminUsers();
      const selected = selectedList.length === 1 ? selectedList[0] : null;
      if (!selected || selected.is_root) return;
      el('profPromptTitle').textContent = 'Đổi tên đăng nhập';
      el('profPromptDesc').textContent = `Nhập tên đăng nhập mới cho tài khoản '${selected.username}'`;
      el('profPromptLabel').textContent = 'Tên đăng nhập mới';
      el('profPromptInput').type = 'text';
      el('profPromptInput').value = selected.username;
      el('profPromptConfirmWrap').classList.add('hidden');
      setStatusMsg('profPromptMsg', '', '');
      promptModalHandler = async () => {
        const newUname = el('profPromptInput').value.trim();
        if (!newUname) {
          setStatusMsg('profPromptMsg', 'Tên đăng nhập không được để trống.', 'err');
          return;
        }
        el('btnProfPromptSubmit').disabled = true;
        try {
          const res = await apiFetch(`/api/admin/users/${selected.id}/username`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username: newUname }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || 'Không thể đổi tên đăng nhập.');
          closeProfModals();
          setStatusMsg('profUsersMsg', data.message || 'Đã đổi tên đăng nhập.', 'ok');
          if (currentUser && selected.id === currentUser.id) {
            await loadProfileTab();
          } else {
            await loadAdminUsersAndTeachers();
            await loadAdminAuditLogs();
          }
        } catch (err) {
          setStatusMsg('profPromptMsg', err.message, 'err');
        } finally {
          el('btnProfPromptSubmit').disabled = false;
        }
      };
      openProfModal('profPromptCard');
    });
  }

  if (el('btnAdminResetPwd')) {
    el('btnAdminResetPwd').addEventListener('click', () => {
      const selectedList = getSelectedAdminUsers();
      const selected = selectedList.length === 1 ? selectedList[0] : null;
      if (!selected) return;
      el('profPromptTitle').textContent = 'Đặt lại mật khẩu';
      el('profPromptDesc').textContent = `Nhập mật khẩu mới cho tài khoản '${selected.username}'`;
      el('profPromptLabel').textContent = 'Mật khẩu mới';
      el('profPromptInput').type = 'password';
      el('profPromptInput').value = '';
      el('profPromptConfirmInput').value = '';
      el('profPromptConfirmWrap').classList.remove('hidden');
      setStatusMsg('profPromptMsg', '', '');
      promptModalHandler = async () => {
        const newPwd = el('profPromptInput').value;
        const cfmPwd = el('profPromptConfirmInput').value;
        if (newPwd.length < 6) {
          setStatusMsg('profPromptMsg', 'Mật khẩu mới phải có tối thiểu 6 ký tự.', 'err');
          return;
        }
        if (newPwd !== cfmPwd) {
          setStatusMsg('profPromptMsg', 'Mật khẩu xác nhận không khớp.', 'err');
          return;
        }
        el('btnProfPromptSubmit').disabled = true;
        try {
          const res = await apiFetch(`/api/admin/users/${selected.id}/reset-password`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ new_password: newPwd }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || 'Không thể đặt lại mật khẩu.');
          closeProfModals();
          setStatusMsg('profUsersMsg', data.message || 'Đã đặt lại mật khẩu thành công.', 'ok');
          await loadAdminAuditLogs();
        } catch (err) {
          setStatusMsg('profPromptMsg', err.message, 'err');
        } finally {
          el('btnProfPromptSubmit').disabled = false;
        }
      };
      openProfModal('profPromptCard');
    });
  }

  if (el('btnAdminToggleActive')) {
    el('btnAdminToggleActive').addEventListener('click', async () => {
      const selectedList = getSelectedAdminUsers();
      if (!selectedList.length) return;
      el('btnAdminToggleActive').disabled = true;
      setStatusMsg('profUsersMsg', 'Đang cập nhật trạng thái...', '');
      try {
        let res;
        if (selectedList.length === 1) {
          res = await apiFetch(`/api/admin/users/${selectedList[0].id}/toggle-active`, { method: 'POST' });
        } else {
          res = await apiFetch('/api/admin/users/batch-toggle-active', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids: selectedList.map((u) => Number(u.id)) }),
          });
        }
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể thay đổi trạng thái tài khoản.');
        setStatusMsg('profUsersMsg', data.message || 'Đã cập nhật trạng thái tài khoản.', 'ok');
        await loadAdminUsersAndTeachers();
        await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profUsersMsg', err.message, 'err');
        updateAdminActionButtons();
      }
    });
  }

  if (el('btnAdminDeleteUser')) {
    el('btnAdminDeleteUser').addEventListener('click', async () => {
      const selectedList = getSelectedAdminUsers();
      if (!selectedList.length) return;
      const deletable = selectedList.filter((u) => {
        const isSelf = Boolean(currentUser && Number(u.id) === Number(currentUser.id));
        return !isSelf && !u.is_root;
      });
      if (!deletable.length) {
        setStatusMsg('profUsersMsg', 'Không thể xóa tài khoản quản trị viên gốc hoặc chính bạn.', 'err');
        return;
      }
      const confirmMsg = deletable.length === 1
        ? `Bạn có chắc chắn muốn xóa vĩnh viễn tài khoản '${deletable[0].username}' khỏi hệ thống?`
        : `Bạn có chắc chắn muốn xóa vĩnh viễn ${deletable.length} tài khoản đã chọn khỏi hệ thống?`;
      if (!window.confirm(confirmMsg)) {
        return;
      }
      el('btnAdminDeleteUser').disabled = true;
      setStatusMsg('profUsersMsg', 'Đang xóa tài khoản...', '');
      try {
        let res;
        if (deletable.length === 1) {
          res = await apiFetch(`/api/admin/users/${deletable[0].id}`, { method: 'DELETE' });
        } else {
          res = await apiFetch('/api/admin/users/batch-delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ids: deletable.map((u) => Number(u.id)) }),
          });
        }
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Không thể xóa tài khoản.');
        deletable.forEach((u) => selectedAdminUserIds.delete(Number(u.id)));
        setStatusMsg('profUsersMsg', data.message || 'Đã xóa tài khoản.', 'ok');
        await loadAdminUsersAndTeachers();
        await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profUsersMsg', err.message, 'err');
        updateAdminActionButtons();
      }
    });
  }

  if (el('btnAdminRefreshUsers')) {
    el('btnAdminRefreshUsers').addEventListener('click', async () => {
      try {
        await loadAdminUsersAndTeachers();
        setStatusMsg('profUsersMsg', 'Đã làm mới danh sách tài khoản.', 'ok');
      } catch (err) {
        setStatusMsg('profUsersMsg', err.message, 'err');
      }
    });
  }

  if (el('btnAdminRefreshAudit')) {
    el('btnAdminRefreshAudit').addEventListener('click', async () => {
      try {
        await loadAdminAuditLogs();
      } catch (err) {
        setStatusMsg('profUsersMsg', err.message, 'err');
      }
    });
  }

  async function boot() {
    const ok = await initMe();
    if (!ok) return;
    await refreshDashboard();
    setInterval(tickServerClock, 250);
    setInterval(refreshDashboard, 2000);
  }

  boot();
})();
