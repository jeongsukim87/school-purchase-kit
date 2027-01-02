/**
 * 물품 결제 «접수함» — 서버 코드 (구글 앱스크립트)
 * 접수 화면(doGet)은 «화면» 파일(Screen.gs)에 있다.
 *
 * 생각 — «쓰기만 되는 우체통»
 *  - 선생님은 로그인 없이 링크를 열고, «접수 코드» (학교 선생님들께만 알려 주는 숫자, 한 번 넣으면 브라우저가 기억)를 넣어 올리기만 한다.
 *    올린 것을 다시 읽어 주는 기능은 없다 (목록·조회 화면이 없으니 남의 접수를 볼 방법이 없다).
 *  - 접수 코드는 시트의 «설정» 탭 B1 칸. 틀리게 10번 넣으면 10분간 막는다.
 *  - 파일·시트는 이 프로젝트를 배포한 결제 담당 선생님의 드라이브에만 있고, 공유하지 않는다.
 *  - 엉뚱한 사람이 올려도 결제 담당 선생님의 확인(그리고 검증기)을 거쳐야 결제된다. 하루 접수 건수에 상한이 있다.
 *  - 결제완료·반려 후 7일, 처리 안 된 접수는 30일 뒤 파일·이름·전화번호를 지운다.
 *  - 이름: «전체»·«모두»·«나» 같은 말은 늘 막는다. 결제 컴퓨터가 «조직도 사람만» 을 켜 두었으면(설정 B3 = 조직도)
 *    «조직도» 탭의 이름만 받는다. 이 검사는 접수 코드를 맞게 넣은 뒤에만 하므로 코드 없이는 명단을 짐작할 수 없다.
 *
 * 처음 설정: 따로 없다. 처음 접수(또는 접수 화면을 처음 연 때)에 시트·폴더·삭제 타이머가 저절로 만들어진다.
 */

var MAX_BYTES = 10 * 1024 * 1024;
var KEEP_DAYS = 7;          // 결제완료·반려 후 보관 일수
var STALE_DAYS = 30;        // 처리 안 된 접수 보관 일수
var DAILY_LIMIT = 60;       // 하루 전체 접수 상한 (장난·과다 업로드 방지)
var HEADERS = ['접수번호', '접수시각', '이름', '전화번호', '품의서파일ID', '견적서파일ID', '상태', '사유', '처리시각', '옥션견적서파일ID'];
var COL = { NO: 1, TIME: 2, NAME: 3, PHONE: 4, PUNUI: 5, QUOTE: 6, STATUS: 7, NOTE: 8, DONE: 9, QUOTE2: 10 };
var RESERVED_NAMES = ['전체', '전교직원', '전직원', '모두', '전체메시지', '전체발송', '나', '나에게', '나한테', '본인'];

/** «설정» 탭: 접수 코드. 결제 담당 선생님이 시트에서 B1 칸을 직접 고치면 바로 바뀐다 (편집기를 열 필요 없음) */
function _makeSettings(ss) {
  var cfg = ss.insertSheet('설정');
  var code = String(Math.floor(100000 + Math.random() * 900000));
  cfg.getRange('A1:B1').setValues([['접수 코드 (선생님들께 알려 주세요 — 바꾸려면 오른쪽 칸을 고치세요)', code]]);
  cfg.setColumnWidth(1, 520);
  _ensureKey(cfg);   // 결제용 열쇠(B2)도 처음부터 만든다 (Api.gs)
}

/** «설정» 탭 A4·B4: 선생님께 보낼 링크(접수 코드 포함). 코드(B1)를 바꾸면 링크도 따라 바뀐다 */
function _writeLink(props) {
  try {
    var url = ScriptApp.getService().getUrl();
    if (!/\/exec$/.test(url || '') || props.getProperty('LINK_URL') === url) return;
    var cfg = SpreadsheetApp.openById(props.getProperty('SHEET_ID')).getSheetByName('설정');
    cfg.getRange('A4').setValue('선생님께 보낼 링크 (접수 코드가 담겨 있습니다 — 학교 선생님들께만 보내세요)');
    cfg.getRange('B4').setFormula('="' + url + '?code="&B1');
    props.setProperty('LINK_URL', url);
  } catch (e) {}   // 링크를 못 적어도 접수 화면은 그대로 열린다
}

/** 예전 배치(«이메일» 칸이 3열에 있음, «설정» 탭 없음)의 시트를 지금 배치로 맞춘다 */
function _migrate(ss) {
  var sh = ss.getSheetByName('접수');
  if (sh.getRange(1, 3).getValue() === '이메일') sh.deleteColumn(3);
  if (!ss.getSheetByName('설정')) _makeSettings(ss);;
}

/** 시트·폴더·삭제 타이머가 없으면 만든다. (잠금 안에서 부를 것) */
function _init() {
  var props = PropertiesService.getScriptProperties();
  if (!props.getProperty('SHEET_ID')) {
    var ss = SpreadsheetApp.create('물품결제 접수 (개인정보 — 공유 금지)');
    var sh = ss.getSheets()[0];
    sh.setName('접수');
    sh.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]).setFontWeight('bold');
    sh.setFrozenRows(1);
    _makeSettings(ss);
    props.setProperty('SHEET_ID', ss.getId());
    props.setProperty('LAYOUT', '2');
  } else if (props.getProperty('LAYOUT') !== '2') {
    _migrate(SpreadsheetApp.openById(props.getProperty('SHEET_ID')));   // 예전 버전으로 만든 시트를 지금 배치로 고친다
    props.setProperty('LAYOUT', '2');
  }
  if (!props.getProperty('FOLDER_ID')) {
    props.setProperty('FOLDER_ID', DriveApp.createFolder('물품결제 접수 파일 (개인정보 — 공유 금지)').getId());
  }
  var has = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'cleanup'; });
  if (!has) ScriptApp.newTrigger('cleanup').timeBased().everyDays(1).atHour(3).create();
  return props;
}

/** 편집기에서 직접 실행하면 시트·폴더 주소를 로그에 보여 준다 (안 눌러도 된다) */
function setup() {
  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    var p = _init();
    Logger.log('시트: ' + SpreadsheetApp.openById(p.getProperty('SHEET_ID')).getUrl());
    Logger.log('폴더: ' + DriveApp.getFolderById(p.getProperty('FOLDER_ID')).getUrl());
  } finally { lock.releaseLock(); }
}

function _normPhone(s) {
  var d = String(s || '').replace(/[^0-9]/g, '');
  if (!/^01[016789]\d{7,8}$/.test(d)) return null;
  return d.length === 10 ? d.replace(/(\d{3})(\d{3})(\d{4})/, '$1-$2-$3') : d.replace(/(\d{3})(\d{4})(\d{4})/, '$1-$2-$3');
}

/** 시트에 «=함수» 로 해석될 글자로 시작하면 앞에 ' 를 붙여 글자로만 취급 */
function _safe(s) { return /^[=+\-@\t\r]/.test(s) ? "'" + s : s; }

/** 공백을 뺀 이름 (비교용) */
function _nname(s) { return String(s || '').replace(/\s+/g, ''); }

/**
 * 접수자 이름 검사 (접수 코드를 맞게 넣은 뒤에만 부른다).
 *  - 한글·영문 2~20자가 아니거나 «전체» 같은 말이면 늘 막는다 (쿨메신저에서 전 교직원에게 가는 말이다).
 *  - 설정 B3 = «조직도» 이고 «조직도» 탭에 이름이 있으면, 그 안의 이름만 받는다. 탭이 비었으면 막지 않는다 (결제 컴퓨터가 확인필요로 돌린다).
 */
function _checkName(ss, name) {
  var n = _nname(name);
  if (!/^[가-힣A-Za-z·\-]{2,20}$/.test(n) || RESERVED_NAMES.indexOf(n) >= 0) {
    throw new Error('이름을 확인해 주세요. 실제 이름(한글·영문 2~20자)을 적어 주세요.');
  }
  var cfg = ss.getSheetByName('설정');
  if (String(cfg.getRange('B3').getValue()).trim() !== '조직도') return;
  var r = ss.getSheetByName('조직도');
  if (!r || r.getLastRow() < 1) return;
  var names = r.getRange(1, 1, r.getLastRow(), 1).getValues().map(function (x) { return _nname(x[0]); });
  if (names.indexOf(n) < 0) {
    throw new Error('쿨메신저 조직도에 없는 이름입니다. 이름을 다시 확인해 주세요. (결제 결과 알림을 받을 수 있는 분만 접수됩니다)');
  }
}

function _savePdf(folder, part, label, no) {
  if (!part || !part.data) throw new Error(label + ' 파일이 없습니다.');
  var bytes = Utilities.base64Decode(part.data);
  if (bytes.length > MAX_BYTES) throw new Error(label + ' 파일이 10MB 를 넘습니다.');
  // 확장자가 아니라 파일 맨 앞 글자(%PDF)로 PDF 인지 확인한다
  if (!(bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46)) throw new Error(label + ' 는 PDF 파일이어야 합니다.');
  var blob = Utilities.newBlob(bytes, 'application/pdf', no + '_' + label + '.pdf');   // 원래 파일 이름은 쓰지 않는다 (이름이 들어 있을 수 있다)
  return folder.createFile(blob).getId();
}

/** 옥션 견적서: 옥션이 «엑셀 저장» 으로 내려주는 파일은 이름만 .xls 이고 속은 표 모양 글자(HTML)다. 원본 그대로만 받는다 */
function _saveExcel(folder, part, label, no) {
  var bytes = Utilities.base64Decode(part.data);
  if (bytes.length > MAX_BYTES) throw new Error(label + ' 파일이 10MB 를 넘습니다.');
  var i = (bytes[0] & 255) === 0xef && (bytes[1] & 255) === 0xbb && (bytes[2] & 255) === 0xbf ? 3 : 0;   // 글자 표시(BOM)와 앞쪽 빈칸·줄바꿈은 건너뛴다
  while (bytes[i] === 32 || (bytes[i] >= 9 && bytes[i] <= 13)) i++;
  if (bytes[i] !== 0x3c) throw new Error(label + ' 는 옥션에서 저장한 원본 파일 그대로 올려 주세요. (엑셀로 열어 다시 저장하면 안 됩니다)');
  var blob = Utilities.newBlob(bytes, 'application/vnd.ms-excel', no + '_' + label + '.xls');
  return folder.createFile(blob).getId();
}

/** 접수 화면에서 부른다. form = {name, phone, punui:{data}, quote:{data}(11번가 PDF), quote2:{data}(옥션 엑셀)} — 견적서는 둘 중 하나 이상 */
function submitOrder(form) {
  var name = String((form && form.name) || '').trim();
  if (name.length < 2 || name.length > 20) throw new Error('이름을 2~20자로 적어 주세요.');
  var phone = _normPhone(form && form.phone);
  if (!phone) throw new Error('전화번호를 확인해 주세요. (예: 010-1234-5678)');

  var cache = CacheService.getScriptCache();
  if (Number(cache.get('fails') || 0) >= 10) throw new Error('코드를 여러 번 틀렸습니다. 10분 뒤에 다시 시도해 주세요.');

  var lock = LockService.getScriptLock();
  if (!lock.tryLock(60000)) throw new Error('접수가 몰려 있습니다. 잠시 뒤 다시 시도해 주세요.');
  try {
    var props = _init();
    var ssheet = SpreadsheetApp.openById(props.getProperty('SHEET_ID'));
    var real = String(ssheet.getSheetByName('설정').getRange('B1').getValue()).trim();
    if (!real || String((form && form.code) || '').trim() !== real) {
      cache.put('fails', String(Number(cache.get('fails') || 0) + 1), 600);   // 10분 안에 10번 틀리면 잠깐 막는다
      throw new Error('접수 코드가 맞지 않습니다. 결제 담당 선생님께 코드를 확인해 주세요.');
    }
    var rid = typeof form.rid === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(form.rid) ? form.rid : '';
    var saved = rid && cache.get('rid:' + rid);
    if (saved) return { no: saved };
    _checkName(ssheet, name);   // 접수 코드를 맞게 넣은 사람에게만 이름 검사 결과를 보여 준다
    var sh = ssheet.getSheetByName('접수');
    var rows = sh.getLastRow() > 1 ? sh.getRange(2, 1, sh.getLastRow() - 1, COL.TIME).getValues() : [];
    var tz = 'Asia/Seoul', day = Utilities.formatDate(new Date(), tz, 'yyMMdd');
    var used = rows.map(function (r) { return String(r[0]); }).filter(function (n) { return n.indexOf(day + '-') === 0; });
    if (used.length >= DAILY_LIMIT) throw new Error('오늘 접수 가능한 건수를 넘었습니다. 결제 담당 선생님께 문의해 주세요.');
    var last = used.reduce(function (m, n) { return Math.max(m, Number(n.slice(day.length + 1)) || 0); }, 0);
    var no = day + '-' + ('00' + (last + 1)).slice(-3);   // 앞쪽 줄을 지워도 번호가 겹치지 않게 가장 큰 번호 다음으로

    var hasQ1 = !!(form.quote && form.quote.data), hasQ2 = !!(form.quote2 && form.quote2.data);
    if (!hasQ1 && !hasQ2) throw new Error('견적서를 하나 이상 올려 주세요. (11번가 PDF 또는 옥션 엑셀)');
    var folder = DriveApp.getFolderById(props.getProperty('FOLDER_ID'));
    var f1 = '', f2 = '', f3 = '', writing = false;
    try {
      f1 = _savePdf(folder, form.punui, '품의서', no);
      if (hasQ1) f2 = _savePdf(folder, form.quote, '견적서', no);
      if (hasQ2) f3 = _saveExcel(folder, form.quote2, '옥션견적서', no);
      if (sh.getRange(1, COL.QUOTE2).getValue() !== HEADERS[COL.QUOTE2 - 1]) sh.getRange(1, COL.QUOTE2).setValue(HEADERS[COL.QUOTE2 - 1]).setFontWeight('bold');
      writing = true;
      sh.appendRow([no, new Date(), _safe(name), "'" + phone, f1, f2, '접수', '', '', f3]);
      SpreadsheetApp.flush();                                       // 시트에 정말 적혔는지 여기서 알 수 있게 바로 쓴다
    } catch (e) {
      // 접수 줄이 안 생겼으면 올라간 파일을 치운다. 줄이 생겼는데 오류만 난 것이면 접수된 것으로 본다
      var wrote = writing ? _hasRow(sh, no) : false;
      if (wrote !== true) {
        _discard([f1, f2, f3], wrote === false);
        throw e;
      }
    }
    if (rid) cache.put('rid:' + rid, no, 21600);   // 응답이 끊겨도 6시간 동안 같은 번호
    return { no: no };
  } finally {
    lock.releaseLock();
  }
}

/**
 * 접수 화면에서 난 오류·선생님이 알려 준 문제를 «피드백» 시트에 쌓는다 (Api.gs 의 _fbSheet·_mask 를 쓴다).
 * 접수 코드가 맞는 화면에서 온 것만 받고 하루 상한이 있다.
 *  r.kind: '화면오류'·'접수실패' = 화면이 저절로 보냄 (못 받아도 아무 말 없이 버린다) / '신고' = 선생님이 직접 적어 보냄
 */
var ERR_PER_DAY = 100;
function reportProblem(r) {
  var manual = !!(r && r.kind === '신고');
  var kind = manual ? '신고' : (r && r.kind === '접수실패' ? '접수실패' : '화면오류');
  var drop = function (msg) { if (manual) throw new Error(msg); return { ok: true }; };   // 저절로 보낸 것에는 늘 같은 답 (코드 짐작에 못 쓰게)
  var text = String((r && r.text) || '').trim().slice(0, 600);
  if (text.length < 2) return drop('무엇이 안 됐는지 적어 주세요.');
  var cache = CacheService.getScriptCache();
  if (Number(cache.get('rfails') || 0) >= 10) return drop('코드를 여러 번 틀렸습니다. 10분 뒤에 다시 시도해 주세요.');
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return drop('바쁩니다. 잠시 뒤 다시 보내 주세요.');
  try {
    var props = _init();
    var ss = SpreadsheetApp.openById(props.getProperty('SHEET_ID'));
    var real = String(ss.getSheetByName('설정').getRange('B1').getValue()).trim();
    if (!real || String((r && r.code) || '').trim() !== real) {
      cache.put('rfails', String(Number(cache.get('rfails') || 0) + 1), 600);
      return drop('접수 코드가 맞지 않습니다. 위의 접수 코드 칸을 확인해 주세요.');
    }
    var day = Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyMMdd');
    var was = String(props.getProperty('ERR_COUNT') || '').split(':');
    var n = was[0] === day ? Number(was[1]) : 0;
    var sh = _fbSheet(ss);
    if (n >= ERR_PER_DAY || sh.getLastRow() >= 2000) return drop('지금은 더 받을 수 없습니다. 결제 담당 선생님께 직접 알려 주세요.');
    sh.appendRow([new Date(), '접수화면', '접수', kind, _safe(_mask(text + ' [' + String((r && r.ua) || '').slice(0, 30) + ']')), '']);
    props.setProperty('ERR_COUNT', day + ':' + (n + 1));
    return { ok: true };
  } finally {
    lock.releaseLock();
  }
}

/** 파일을 지운다. 지웠거나 이미 없으면 true, 드라이브 오류로 못 지웠으면 false (번호를 남겨 두고 다음에 다시 지운다) */
function _purge(id) {
  if (!id) return true;
  var gone = function (e) { return /not found|no item with the given id|찾을 수 없/i.test(String(e && e.message || e)); };
  try { Drive.Files.remove(id); return true; }            // 고급 서비스(Drive v3): 휴지통을 거치지 않고 바로 지운다
  catch (e) {
    if (gone(e)) return true;
    try { DriveApp.getFileById(id).setTrashed(true); return true; } catch (e2) { return gone(e2); }
  }
}

/** 이 접수번호가 시트에 있는가. 시트를 읽지 못하면 null (모름) */
function _hasRow(sh, no) {
  try {
    var n = sh.getLastRow() - 1;
    return n > 0 && sh.getRange(2, 1, n, 1).getValues().some(function (r) { return String(r[0]) === no; });
  } catch (e) { return null; }
}

/** 접수되지 못한 파일을 치운다. 지금 못 지우거나(또는 접수 여부를 모르면) 파일 번호만 적어 두고 cleanup 이 밤에 다시 본다 */
function _discard(ids, now) {
  ids = ids.filter(function (id) { return id && !(now && _purge(id)); });
  if (!ids.length) return;
  try {
    var props = PropertiesService.getScriptProperties();
    props.setProperty('LEFTOVER', JSON.stringify(_leftover(props).concat(ids).slice(-150)));
  } catch (e) {}
}
function _leftover(props) {
  try { return JSON.parse(props.getProperty('LEFTOVER') || '[]'); } catch (e) { return []; }
}

/** 적어 둔 파일 가운데 접수 시트에 없는 것만 지운다 (접수된 파일은 건드리지 않는다). 못 지운 것은 다시 적어 둔다 */
function _sweepLeftover(props, rows) {
  var ids = _leftover(props);
  if (!ids.length) return;
  var used = {};
  rows.forEach(function (r) { [COL.PUNUI, COL.QUOTE, COL.QUOTE2].forEach(function (c) { if (r[c - 1]) used[r[c - 1]] = 1; }); });
  var left = ids.filter(function (id) { return !used[id] && !_purge(id); });
  if (left.length) props.setProperty('LEFTOVER', JSON.stringify(left)); else props.deleteProperty('LEFTOVER');
}

/** 매일 밤: 보관 기간이 지난 접수의 파일·이름·전화번호를 지운다. 접수번호·시각·상태는 기록으로 남긴다. */
function cleanup() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(60000)) return;                       // 접수 중이면 다음 날 다시 한다
  try { _cleanup(); } finally { lock.releaseLock(); }
}
function _cleanup() {
  var props = PropertiesService.getScriptProperties(), id = props.getProperty('SHEET_ID');
  if (!id) return;
  var sh = SpreadsheetApp.openById(id).getSheetByName('접수');
  var now = new Date().getTime(), day = 86400000;
  var rows = sh.getLastRow() > 1 ? sh.getRange(2, 1, sh.getLastRow() - 1, COL.QUOTE2).getValues() : [];
  _sweepLeftover(props, rows);
  rows.forEach(function (r, i) {
    if (!r[COL.PUNUI - 1] && !r[COL.QUOTE - 1] && !r[COL.QUOTE2 - 1] && !r[COL.PHONE - 1]) return;   // 이미 지움
    var st = r[COL.STATUS - 1], done = r[COL.DONE - 1];
    var finished = st === '결제완료' || st === '반려';
    if (finished && !done) {                                         // 시트에서 손으로 끝냈다고 바꾼 건: 오늘을 끝난 날로 적고 7일을 센다
      done = new Date(now);
      sh.getRange(i + 2, COL.DONE).setValue(done);
    }
    // 끝난 건은 «끝난 날부터 7일», 안 끝난 건만 «접수한 날부터 30일»
    var old = finished && now - new Date(done).getTime() > KEEP_DAYS * day;
    var stale = !finished && now - new Date(r[COL.TIME - 1]).getTime() > STALE_DAYS * day;
    var retry = r[COL.NAME - 1] === '(삭제됨)';                      // 지난번에 파일을 못 지운 건
    if (old || stale || retry) {
      var keep = function (c) { return _purge(r[c - 1]) ? '' : r[c - 1]; };   // 못 지운 파일은 번호를 남겨 내일 다시 지운다
      var row = i + 2;
      sh.getRange(row, COL.NAME, 1, 4).setValues([['(삭제됨)', '', keep(COL.PUNUI), keep(COL.QUOTE)]]);
      sh.getRange(row, COL.QUOTE2).setValue(keep(COL.QUOTE2));
      if (stale) sh.getRange(row, COL.NOTE).setValue('기간 경과로 삭제');
    }
  });
}
