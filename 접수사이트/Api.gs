/**
 * 결제용 컴퓨터 전용 창구 (POST). 접수 화면과 달리 «읽기»가 된다 → 열쇠(시트 «설정» B2)가 없으면 아무것도 주지 않는다.
 * 요청: JSON {key, action, ...}
 *   link                      → 접수 코드가 포함된 접수 화면 주소
 *   list                      → 상태가 «접수»·«검증통과»·«확인필요» 인 건 목록 (접수번호·시각·이름·전화번호·상태)
 *   file  {no, kind}          → kind = 'punui' | 'quote'(11번가 PDF) | 'quote2'(옥션 엑셀) : 파일을 base64 로 (없으면 ok:false)
 *   status{no, status, note}  → 상태(접수·검증통과·확인필요·반려·결제완료)·사유를 적는다
 *   roster{names[], enforce}  → 쿨메신저 조직도 이름 명단을 «조직도» 탭에 통째로 바꿔 쓰고, 설정 B3 에 접수자 이름 제한(조직도/자유)을 적는다.
 *                               명단이 비어 있으면 제한을 켜지 않는다 (정상 접수가 모두 막히는 일을 막는다)
 *   feedback{ver, stage, kind, text} → «피드백» 시트에 한 줄 쌓는다 (개인정보는 보내는 쪽과 여기서 한 번씩 더 가린다)
 *   feedback_list             → 아직 «확인» 표시가 없는 피드백 목록 (개발자가 읽는다)
 *   feedback_mark{rows}       → 읽은 피드백(행 번호 목록)에 «확인» 표시
 */
function _mask(s) {
  return String(s || '').slice(0, 1500)
    .replace(/[\w.+-]+@[\w-]+(\.[\w-]+)+/g, '[메일]')
    .replace(/0\d{1,2}[-.\s]?\d{3,4}[-.\s]?\d{4}/g, '[전화]')
    .replace(/\d{6}-\d{3}/g, '[접수번호]')
    .replace(/\d{5,}/g, '[숫자]');
}
function _fbSheet(ss) {
  var f = ss.getSheetByName('피드백');
  if (!f) {
    f = ss.insertSheet('피드백');
    f.getRange(1, 1, 1, 6).setValues([['시각', '키트버전', '단계', '종류', '내용', '처리']]).setFontWeight('bold');
    f.setFrozenRows(1);
  }
  return f;
}

/** «설정» B2: 결제용 컴퓨터가 접수함을 읽을 때 쓰는 열쇠 (선생님들께 알리지 않는다) */
function _ensureKey(cfg) {
  if (String(cfg.getRange('B2').getValue()).trim()) return;
  var k = typeof FIRST_KEY === 'string' && FIRST_KEY.length === 32 ? FIRST_KEY : '';
  while (k.length < 32) k += Utilities.getUuid().replace(/-/g, '');
  cfg.getRange('A2:B2').setValues([['결제용 컴퓨터 열쇠 (선생님들께 알리지 마세요 — 결제 컴퓨터 설정에만 씁니다)', k.slice(0, 32)]]);
}

function doPost(e) {
  var out = function (o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); };
  var cache = CacheService.getScriptCache();
  if (Number(cache.get('afails') || 0) >= 10) return out({ ok: false, error: '열쇠를 여러 번 틀렸습니다. 10분 뒤 다시.' });
  var req;
  try { req = JSON.parse(e.postData.contents); } catch (x) { return out({ ok: false, error: '요청 형식 오류' }); }
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(60000)) return out({ ok: false, error: '바쁩니다. 잠시 뒤 다시.' });
  try {
    var props = _init();
    var ss = SpreadsheetApp.openById(props.getProperty('SHEET_ID'));
    _ensureKey(ss.getSheetByName('설정'));   // 열쇠가 아직 없으면 만든다
    var real = String(ss.getSheetByName('설정').getRange('B2').getValue()).trim();
    if (!real || String(req.key || '') !== real) {
      cache.put('afails', String(Number(cache.get('afails') || 0) + 1), 600);
      return out({ ok: false, error: '열쇠가 맞지 않습니다.' });
    }
    if (req.action === 'sheet') return out({ ok: true, url: ss.getUrl() });
    if (req.action === 'link') {
      var code = String(ss.getSheetByName('설정').getRange('B1').getValue()).trim();
      var url = ScriptApp.getService().getUrl();
      if (!code || !/\/exec$/.test(url || '')) return out({ ok: false });
      return out({ ok: true, url: url + '?code=' + encodeURIComponent(code) });
    }
    var sh = ss.getSheetByName('접수');
    var n = sh.getLastRow() - 1;
    var rows = n > 0 ? sh.getRange(2, 1, n, COL.QUOTE2).getValues() : [];
    var find = function (no) { for (var i = 0; i < rows.length; i++) if (String(rows[i][0]) === String(no)) return i; return -1; };
    var tz = 'Asia/Seoul';

    if (req.action === 'list') {
      var list = [];
      rows.forEach(function (r) {
        var st = r[COL.STATUS - 1];
        if ((st === '접수' || st === '검증통과' || st === '확인필요') && r[COL.PUNUI - 1] && r[COL.NAME - 1] !== '(삭제됨)') {
          list.push({ no: String(r[0]), time: Utilities.formatDate(new Date(r[1]), tz, 'yyyy-MM-dd HH:mm'),
                      name: String(r[COL.NAME - 1]), phone: String(r[COL.PHONE - 1]).replace(/^'/, ''), status: st });
        }
      });
      return out({ ok: true, list: list });
    }
    if (req.action === 'file') {
      var i = find(req.no);
      if (i < 0) return out({ ok: false, error: '그런 접수번호가 없습니다.' });
      var col = req.kind === 'quote' ? COL.QUOTE : (req.kind === 'quote2' ? COL.QUOTE2 : COL.PUNUI);
      var id = rows[i][col - 1];
      if (!id) return out({ ok: false, error: '파일이 없습니다.', none: true });
      return out({ ok: true, data: Utilities.base64Encode(DriveApp.getFileById(id).getBlob().getBytes()) });
    }
    if (req.action === 'status') {
      var j = find(req.no);
      if (j < 0) return out({ ok: false, error: '그런 접수번호가 없습니다.' });
      if (req.practice && (String(rows[j][COL.PHONE - 1]).replace(/\D/g, '') !== '01000000000' ||
          rows[j][COL.STATUS - 1] === '결제완료')) return out({ ok: false, error: '연습 건을 확인하세요.' });
      if (['접수', '검증통과', '확인필요', '반려', '결제완료'].indexOf(req.status) < 0) return out({ ok: false, error: '상태 값 오류' });
      var row = j + 2;
      sh.getRange(row, COL.STATUS).setValue(req.status);
      sh.getRange(row, COL.NOTE).setValue(_safe(String(req.note || '').slice(0, 500)));
      var fin = req.status === '반려' || req.status === '결제완료';
      sh.getRange(row, COL.DONE).setValue(fin ? new Date() : '');
      return out({ ok: true });
    }
    if (req.action === 'roster') {
      var seen = {}, names = [];
      (req.names || []).forEach(function (x) {
        var t = _nname(x);
        if (/^[가-힣A-Za-z·\-]{2,20}$/.test(t) && RESERVED_NAMES.indexOf(t) < 0 && !seen[t] && names.length < 3000) { seen[t] = 1; names.push(t); }
      });
      var rs = ss.getSheetByName('조직도') || ss.insertSheet('조직도');
      rs.clearContents();
      if (names.length) rs.getRange(1, 1, names.length, 1).setValues(names.map(function (t) { return [t]; }));
      var on = !!req.enforce && names.length > 0;
      ss.getSheetByName('설정').getRange('A3:B3').setValues([['접수자 이름 제한 — 결제 컴퓨터 위젯이 바꿉니다 (직접 고치지 마세요). «조직도» = 조직도 탭의 이름만 접수, «자유» = 제한 없음', on ? '조직도' : '자유']]);
      return out({ ok: true, count: names.length, enforced: on });
    }
    if (req.action === 'feedback') {
      var fb = _fbSheet(ss);
      if (fb.getLastRow() >= 2000) return out({ ok: false, error: '피드백이 너무 많이 쌓여 있습니다. 먼저 정리해 주세요.' });
      fb.appendRow([new Date(), _safe(_mask(req.ver).slice(0, 30)), _safe(_mask(req.stage).slice(0, 30)),
                    _safe(_mask(req.kind).slice(0, 30)), _safe(_mask(req.text)), '']);
      return out({ ok: true });
    }
    if (req.action === 'feedback_list') {
      var fs = _fbSheet(ss), m = fs.getLastRow() - 1, items = [];
      var fr = m > 0 ? fs.getRange(2, 1, m, 6).getValues() : [];
      fr.forEach(function (r, k) {
        if (!String(r[5]).trim()) items.push({ row: k + 2, time: Utilities.formatDate(new Date(r[0]), tz, 'yyyy-MM-dd HH:mm'),
                                              ver: String(r[1]), stage: String(r[2]), kind: String(r[3]), text: String(r[4]) });
      });
      return out({ ok: true, list: items });
    }
    if (req.action === 'feedback_mark') {
      var fm = _fbSheet(ss);
      (req.rows || []).forEach(function (n) { n = Number(n); if (n >= 2 && n <= fm.getLastRow()) fm.getRange(n, 6).setValue('확인'); });
      return out({ ok: true });
    }
    return out({ ok: false, error: '알 수 없는 요청' });
  } catch (err) {
    return out({ ok: false, error: String(err && err.message || err) });
  } finally { lock.releaseLock(); }
}
