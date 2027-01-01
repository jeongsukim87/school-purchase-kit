/** 접수 화면. (HTML 파일 대신 문자열로 넣었다 — String.raw 라서 정규식의 \ 가 그대로 남는다) */
function doGet() {
  // 화면을 처음 연 때에도 시트·폴더·타이머가 없으면 만든다 (결제 담당 선생님이 «시험 삼아 열어 보면» 시트가 생긴다)
  var lock = LockService.getScriptLock();
  if (lock.tryLock(20000)) { try { _writeLink(_init()); } finally { lock.releaseLock(); } }
  return HtmlService.createHtmlOutput(INDEX_HTML).setTitle('물품 결제 접수');
}

var INDEX_HTML = String.raw`<!DOCTYPE html>
<html lang="ko">
<head>
<base target="_top">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    --ink: #1e3133;
    --muted: #4d6265;
    --accent: #17615b;
    --soft: #edf5f1;
    --line: #d8e3de;
    --surface: #fff;
  }
  *, *::before, *::after { box-sizing: border-box; }
  body {
    margin: 0;
    background: #f3f6f3;
    color: var(--ink);
    font: 1rem/1.55 system-ui, 'Malgun Gothic', sans-serif;
  }
  h1, h2, p { margin: 0; }
  .page { max-width: 65rem; margin: 0 auto; padding: 24px 14px 36px; }
  .page-header { display: flex; align-items: center; gap: 12px; margin-bottom: 20px; }
  .page-icon {
    width: 46px; height: 46px; flex: 0 0 auto;
    display: grid; place-items: center; border-radius: 14px;
    background: var(--accent); color: white;
  }
  h1 { font-size: clamp(1.65rem, 5vw, 2.25rem); line-height: 1.25; letter-spacing: -.035em; }
  h2 { font-size: 1.15rem; letter-spacing: -.02em; }
  .layout { display: grid; gap: 16px; }
  .card {
    min-width: 0; padding: 18px; border: 1px solid var(--line); border-radius: 18px;
    background: var(--surface); box-shadow: 0 4px 16px #223e3409;
  }
  .steps { list-style: none; margin: 14px 0 0; padding: 0; }
  .steps li { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 10px; align-items: start; }
  .steps li + li { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); }
  .step-number {
    display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%;
    background: var(--soft); color: var(--accent); font-size: .875rem; font-weight: 750;
  }
  .steps strong { display: block; }
  .steps p, .hint, .privacy { color: var(--muted); font-size: .875rem; }
  .privacy {
    display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: start; gap: 9px;
    margin-top: 18px; padding: 11px 12px; border-radius: 10px; background: var(--soft);
  }
  .privacy svg { margin-top: 2px; color: var(--accent); }
  .privacy strong { color: var(--accent); }
  .fields { display: grid; gap: 14px; margin-top: 14px; }
  .field { min-width: 0; }
  .field > label { display: block; margin-bottom: 5px; font-weight: 700; }
  .hint { display: block; margin-top: 2px; font-weight: 400; }
  .limit { color: var(--muted); font-size: .875rem; font-weight: 400; }
  input, button { font: inherit; }
  input[type=text], input[type=tel] {
    width: 100%; min-height: 48px; padding: 10px 12px; border: 1px solid #a6b9b3;
    border-radius: 10px; background: var(--surface); color: var(--ink);
  }
  .uploads { margin-top: 20px; padding-top: 16px; border-top: 1px solid var(--line); }
  .picker {
    position: relative; min-height: 54px; display: flex; flex-wrap: wrap; align-items: center;
    gap: 7px 10px; padding: 8px; border: 1px dashed #8da9a0; border-radius: 10px; background: #f7faf8;
  }
  .picker input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
  .picker-action {
    padding: 6px 9px; border-radius: 7px; background: var(--soft); color: var(--accent);
    font-size: .875rem; font-weight: 750;
  }
  .file-name { flex: 1 1 8rem; min-width: 0; color: var(--muted); font-size: .875rem; overflow-wrap: anywhere; }
  .file-name.selected { color: var(--ink); font-weight: 650; }
  .confirm { display: flex; gap: 10px; align-items: flex-start; margin-top: 18px; padding: 12px; border: 1px solid var(--line); border-radius: 10px; background: #f7faf8; font-size: .9375rem; line-height: 1.5; cursor: pointer; }
  .confirm input { width: 22px; height: 22px; flex: 0 0 auto; margin: 1px 0 0; accent-color: var(--accent); }
  button {
    width: 100%; min-height: 54px; margin-top: 20px; padding: 12px 16px; border: 0;
    border-radius: 11px; background: var(--accent); color: white; font-size: 1.0625rem;
    font-weight: 750; cursor: pointer;
  }
  button:disabled { background: #496764; cursor: wait; }
  .linklike { width: auto; min-height: 44px; margin-top: 8px; padding: 8px 4px; background: none; color: var(--accent); font-size: .9375rem; font-weight: 650; text-decoration: underline; }
  .linklike:disabled { background: none; color: var(--muted); }
  .linklike:not(:disabled):hover { background: var(--soft); }
  textarea { display: block; width: 100%; margin-top: 5px; padding: 10px 12px; border: 1px solid #a6b9b3; border-radius: 10px; font: inherit; color: var(--ink); resize: vertical; }
  input:focus-visible, button:focus-visible, .picker:focus-within { outline: 3px solid #227e73; outline-offset: 3px; }
  @media (hover: hover) {
    button:not(:disabled):hover { background: #104e49; }
    .picker:hover { border-color: var(--accent); background: var(--soft); }
  }
  #msg {
    display: none; margin-top: 14px; padding: 12px 14px; border: 1px solid;
    border-inline-start-width: 4px; border-radius: 9px; font-weight: 650; overflow-wrap: anywhere;
  }
  .ok { background: #e9f6ed; color: #195733; border-color: #a1cdb0; border-inline-start-color: #2f8050; }
  .err { background: #fff0ed; color: #822c24; border-color: #e5b3ac; border-inline-start-color: #b5493b; }
  @media (min-width: 48rem) {
    .page { padding: 44px 24px; }
    .page-header { margin-bottom: 24px; }
    .layout { grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); align-items: start; gap: 20px; }
    .card { padding: 24px; }
    .contact { grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: end; }
    .contact .field:first-child { grid-column: 1 / -1; }
  }
</style>
</head>
<body>
<main class="page">
  <header class="page-header">
    <span class="page-icon" aria-hidden="true">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
        <path d="M9 5H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-3"/>
        <rect x="9" y="3" width="6" height="4" rx="1"/>
        <path d="m9 14 2 2 4-4"/>
      </svg>
    </span>
    <h1>물품 결제 접수</h1>
  </header>

  <div class="layout">
    <section class="card" aria-labelledby="steps-title">
      <h2 id="steps-title">접수 순서</h2>
      <ol class="steps" role="list">
        <li>
          <span class="step-number" aria-hidden="true">1</span>
          <div><strong>견적서 저장</strong><p>11번가는 견적서를 PDF로, 옥션은 견적서를 엑셀(.xls)로 저장하세요. 품의를 두 곳에 나눠 샀다면 둘 다 올립니다.</p></div>
        </li>
        <li>
          <span class="step-number" aria-hidden="true">2</span>
          <div><strong>지출품의서 PDF 저장</strong><p>에듀파인에서 <strong style="display:inline">결재가 모두 끝난</strong> 지출품의서를 PDF로 저장하세요. 결재선 마지막 결재자의 승인일자가 보여야 하고, 여러 쪽이면 <strong style="display:inline">모든 쪽</strong>이 들어 있어야 합니다.</p></div>
        </li>
        <li>
          <span class="step-number" aria-hidden="true">3</span>
          <div><strong>입력 후 접수</strong><p>접수 정보를 입력하고 지출품의서 PDF와 견적서(11번가 PDF 또는 옥션 엑셀)를 첨부한 뒤 ‘접수’를 누르세요.</p></div>
        </li>
      </ol>
      <aside class="privacy" aria-label="개인정보 안내">
        <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>
        </svg>
        <p>접수한 내용은 결제 담당 선생님만 볼 수 있으며, <strong>결제 후 7일이 지나면 자동 삭제됩니다.</strong></p>
      </aside>
    </section>

    <section class="card" aria-labelledby="details-title">
      <h2 id="details-title">접수 정보</h2>
      <div class="fields contact">
        <div class="field">
          <label for="code">접수 코드</label>
          <input type="text" id="code" inputmode="numeric" autocomplete="off" aria-describedby="code-hint">
          <small class="hint" id="code-hint">결제 담당 선생님께 받은 숫자입니다. 접수 후 이 기기에 기억됩니다.</small>
        </div>
        <div class="field">
          <label for="name">이름</label>
          <input type="text" id="name" maxlength="20" autocomplete="off" aria-describedby="name-hint">
          <small class="hint" id="name-hint">쿨메신저에 표시되는 이름으로 적어 주세요. (결제 결과 알림을 받습니다)</small>
        </div>
        <div class="field">
          <label for="phone">전화번호 <small class="limit">(배송 연락용)</small></label>
          <input type="tel" id="phone" autocomplete="off">
        </div>
      </div>
      <div class="fields uploads">
        <div class="field">
          <label for="punui">지출품의서 PDF <small class="limit">(10MB 이하)</small></label>
          <div class="picker">
            <span class="picker-action" aria-hidden="true">파일 선택</span>
            <span class="file-name" id="punui-filename" aria-hidden="true">선택한 파일 없음</span>
            <input type="file" id="punui" accept="application/pdf,.pdf">
          </div>
          <button type="button" class="clear-file" data-for="punui" style="display:none;width:auto;min-height:0;padding:2px 0;margin-top:4px;background:none;border:0;color:#822c24;text-decoration:underline;cursor:pointer;font-size:13px">선택 취소</button>
        </div>
        <div class="field">
          <label for="quote">11번가 견적서 PDF <small class="limit">(11번가에서 샀다면 · 10MB 이하)</small></label>
          <div class="picker">
            <span class="picker-action" aria-hidden="true">파일 선택</span>
            <span class="file-name" id="quote-filename" aria-hidden="true">선택한 파일 없음</span>
            <input type="file" id="quote" accept="application/pdf,.pdf">
          </div>
          <button type="button" class="clear-file" data-for="quote" style="display:none;width:auto;min-height:0;padding:2px 0;margin-top:4px;background:none;border:0;color:#822c24;text-decoration:underline;cursor:pointer;font-size:13px">선택 취소</button>
        </div>
        <div class="field">
          <label for="quote2">옥션 견적서 엑셀 <small class="limit">(옥션에서 샀다면 · 10MB 이하)</small></label>
          <div class="picker">
            <span class="picker-action" aria-hidden="true">파일 선택</span>
            <span class="file-name" id="quote2-filename" aria-hidden="true">선택한 파일 없음</span>
            <input type="file" id="quote2" accept=".xls,application/vnd.ms-excel">
          </div>
          <button type="button" class="clear-file" data-for="quote2" style="display:none;width:auto;min-height:0;padding:2px 0;margin-top:4px;background:none;border:0;color:#822c24;text-decoration:underline;cursor:pointer;font-size:13px">선택 취소</button>
        </div>
      </div>
      <label class="confirm" for="done">
        <input type="checkbox" id="done">
        <span>올리는 지출품의서는 <strong>결재가 모두 끝난</strong> 문서이고, <strong>모든 쪽</strong>이 들어 있습니다.</span>
      </label>
      <button type="button" id="go" onclick="send()">접수</button>
      <div role="status" aria-live="polite" aria-atomic="true"><div id="msg"></div></div>
      <button type="button" class="linklike" id="help-open" aria-expanded="false" aria-controls="help">접수가 안 되거나 불편한가요? 알려 주기</button>
      <div id="help" hidden>
        <label for="help-text">무엇이 안 됐는지 적어 주세요 <small class="limit">(이름·전화번호는 쓰지 마세요)</small></label>
        <textarea id="help-text" rows="3" maxlength="300"></textarea>
        <button type="button" class="linklike" id="help-send">보내기</button>
        <p class="hint" id="help-msg" role="status"></p>
      </div>
    </section>
  </div>
</main>

<script>
var MAX = 10 * 1024 * 1024;
// 오류 모으기: 화면에서 난 오류와 «접수가 안 된» 까닭을 접수함의 «피드백» 시트에 남긴다. 이름·전화번호·파일 이름은 지우고 보낸다
var reported = {}, reportCount = 0;
function val(id) { var el = document.getElementById(id); return el ? el.value.trim() : ''; }
function scrub(t) {
  t = String(t || '');
  ['name', 'phone'].forEach(function (id) { var v = val(id); if (v.length >= 2) t = t.split(v).join('[가림]'); });
  ['punui', 'quote', 'quote2'].forEach(function (id) { var el = document.getElementById(id), f = el && el.files[0]; if (f) t = t.split(f.name).join('[파일]'); });
  return t.slice(0, 500);
}
function browserKind() {
  var u = navigator.userAgent;
  var b = /KAKAOTALK/i.test(u) ? '카톡 안 브라우저' : /Whale/.test(u) ? '웨일' : /SamsungBrowser/.test(u) ? '삼성' : /Edg/.test(u) ? '엣지' : /Chrome|CriOS/.test(u) ? '크롬' : /Safari/.test(u) ? '사파리' : '기타';
  return (/Mobi|Android|iPhone|iPad/.test(u) ? '휴대폰 ' : '컴퓨터 ') + b;
}
function report(kind, text) {
  try {
    var msg = scrub(text);
    if (!val('code') || reported[kind + msg] || reportCount >= 5) return;
    reported[kind + msg] = true; reportCount++;
    google.script.run.withFailureHandler(function () {}).reportProblem({ code: val('code'), kind: kind, text: msg, ua: browserKind() });
  } catch (e) {}
}
window.addEventListener('error', function (e) { report('화면오류', e.message + ' (줄 ' + e.lineno + ')'); });
window.addEventListener('unhandledrejection', function (e) { report('화면오류', String((e.reason && e.reason.message) || e.reason)); });
try { document.getElementById('code').value = localStorage.getItem('orderCode') || ''; document.getElementById('name').value = localStorage.getItem('orderName') || ''; document.getElementById('phone').value = localStorage.getItem('orderPhone') || ''; } catch (e) {}
// 링크에 접수 코드가 담겨 있으면(…/exec?code=123456) 저절로 넣는다. 기억해 둔 예전 코드보다 링크의 코드가 먼저다
try { google.script.url.getLocation(function (loc) { var c = loc && loc.parameter && loc.parameter.code; if (c) { document.getElementById('code').value = String(c).slice(0, 30); document.getElementById('code-hint').textContent = '링크에 담긴 접수 코드를 자동으로 넣었습니다.'; } }); } catch (e) {}
function plain(e) { return String(e.message || e).replace(/^(?:(?:Uncaught\s+)?(?:Error|Exception):\s*)+/, ''); }      // 서버 안내 앞에 붙는 영어 «Error:» 를 뗀다
function show(text, ok) { var m = document.getElementById('msg'); m.textContent = text; m.className = ok ? 'ok' : 'err'; m.setAttribute('role', ok ? 'status' : 'alert'); m.style.display = 'block'; try { m.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (e) {} }
function readB64(file) {
  return new Promise(function (res, rej) {
    var r = new FileReader();
    r.onload = function () { res(String(r.result).split(',')[1]); };
    r.onerror = function () { rej(new Error('파일을 읽지 못했습니다.')); };
    r.readAsDataURL(file);
  });
}
function check(f, label) {
  if (!f) throw new Error(label + ' 파일을 골라 주세요.');
  if (f.size > MAX) throw new Error(label + ' 파일이 10MB 를 넘습니다.');
  if (!/\.pdf$/i.test(f.name)) throw new Error(label + ' 는 PDF 파일이어야 합니다.');
}
function checkXls(f, label) {
  if (f.size > MAX) throw new Error(label + ' 파일이 10MB 를 넘습니다.');
  if (!/\.xls$/i.test(f.name)) throw new Error(label + ' 는 옥션에서 저장한 엑셀(.xls) 파일이어야 합니다.');
}
var rid = '', lastSubmission = null;
function newRid() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  var bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  var hex = '';
  for (var i = 0; i < bytes.length; i++) {
    if (i === 4 || i === 6 || i === 8 || i === 10) hex += '-';
    hex += ('0' + bytes[i].toString(16)).slice(-2);
  }
  return hex;
}
function updateFileName(input) {
  var file = input.files[0];
  var name = document.getElementById(input.id + '-filename');
  name.textContent = file ? file.name : '선택한 파일 없음';
  name.classList.toggle('selected', Boolean(file));
  var b = document.querySelector('.clear-file[data-for="' + input.id + '"]'); if (b) b.style.display = file ? 'inline-block' : 'none';
}
Array.prototype.forEach.call(document.querySelectorAll('.clear-file'), function (b) {
  b.addEventListener('click', function () { var i = document.getElementById(b.getAttribute('data-for')); i.value = ''; updateFileName(i); });
});
['punui', 'quote', 'quote2'].forEach(function (id) {
  var input = document.getElementById(id);
  input.addEventListener('change', function () { updateFileName(input); });
  updateFileName(input);
});
async function send() {
  var btn = document.getElementById('go');
  try {
    var code = document.getElementById('code').value.trim(), name = document.getElementById('name').value.trim(), phone = document.getElementById('phone').value.trim();
    var f1 = document.getElementById('punui').files[0], f2 = document.getElementById('quote').files[0], f3 = document.getElementById('quote2').files[0];
    if (!code) throw new Error('접수 코드를 넣어 주세요.');
    if (name.length < 2) throw new Error('이름을 적어 주세요.');
    if (!/^01[016789][-\s]?\d{3,4}[-\s]?\d{4}$/.test(phone)) throw new Error('전화번호를 확인해 주세요. (예: 010-1234-5678)');
    check(f1, '지출품의서');
    if (!document.getElementById('done').checked) throw new Error('지출품의서의 결재가 모두 끝났고 모든 쪽이 들어 있는지 확인한 뒤 체크해 주세요.');
    if (!f2 && !f3) throw new Error('견적서를 하나 이상 골라 주세요. (11번가 PDF 또는 옥션 엑셀)');
    if (f2) check(f2, '11번가 견적서'); if (f3) checkXls(f3, '옥션 견적서');
    btn.disabled = true; btn.textContent = '올리는 중…';
    var punui = await readB64(f1), quote = f2 ? await readB64(f2) : null, quote2 = f3 ? await readB64(f3) : null;
    var current = [name, phone, punui, quote, quote2];
    if (!lastSubmission || current.some(function (v, i) { return v !== lastSubmission[i]; })) {
      rid = newRid();
      lastSubmission = current;
    }
    var data = { rid: rid, code: code, name: name, phone: phone, punui: { data: punui },
                 quote: f2 ? { data: quote } : null, quote2: f3 ? { data: quote2 } : null };
    google.script.run
      .withSuccessHandler(function (r) {
        rid = '';
        lastSubmission = null;
        try { localStorage.setItem('orderCode', code); localStorage.setItem('orderName', name); localStorage.setItem('orderPhone', phone); } catch (e) {}
        show('접수되었습니다. 접수번호 ' + r.no + ' — 결제 담당 선생님이 확인 후 결제합니다. 결과는 «' + name + '» 선생님의 쿨메신저로 알려 드립니다. 이름이 다르면 다시 접수해 주세요.', true);
        document.getElementById('punui').value = ''; document.getElementById('quote').value = ''; document.getElementById('quote2').value = '';
        document.getElementById('done').checked = false;
        updateFileName(document.getElementById('punui'));
        updateFileName(document.getElementById('quote')); updateFileName(document.getElementById('quote2'));
        btn.disabled = false; btn.textContent = '접수';
      })
      .withFailureHandler(function (e) { var t = plain(e); show(t, false); if (!/코드/.test(t)) report('접수실패', t); btn.disabled = false; btn.textContent = '접수'; })
      .submitOrder(data);
  } catch (e) { show(e.message, false); report('접수실패', e.message); btn.disabled = false; btn.textContent = '접수'; }
}
// 선생님이 직접 알려 주기
document.getElementById('help-open').addEventListener('click', function () {
  var box = document.getElementById('help'); box.hidden = !box.hidden;
  this.setAttribute('aria-expanded', String(!box.hidden));
  if (!box.hidden) document.getElementById('help-text').focus();
});
document.getElementById('help-send').addEventListener('click', function () {
  var b = this, out = document.getElementById('help-msg'), text = val('help-text');
  if (text.length < 2) { out.textContent = '무엇이 안 됐는지 적어 주세요.'; return; }
  if (!val('code')) { out.textContent = '위의 접수 코드를 먼저 넣어 주세요.'; return; }
  var m = document.getElementById('msg'), seen = m.textContent ? ' / 화면에 나온 말: ' + m.textContent : '';
  b.disabled = true; out.textContent = '보내는 중…';
  google.script.run
    .withSuccessHandler(function () { document.getElementById('help-text').value = ''; b.disabled = false; out.textContent = '보냈습니다. 고맙습니다. 결제 담당 선생님이 확인합니다.'; })
    .withFailureHandler(function (e) { b.disabled = false; out.textContent = plain(e); })
    .reportProblem({ code: val('code'), kind: '신고', text: scrub(text + seen), ua: browserKind() });
});
</script>
</body>
</html>
`;
