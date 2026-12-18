/**
 * 결제용 컴퓨터 전용 창구 (POST). 접수 화면과 달리 «읽기»가 된다 → 열쇠(시트 «설정» B2)가 없으면 아무것도 주지 않는다.
 * 요청: JSON {key, action, ...}
 *   list                      → 상태가 «접수»·«검증통과»·«확인필요» 인 건 목록 (접수번호·시각·이름·전화번호·상태)
 *   file  {no, kind}          → kind = 'punui' | 'quote'(11번가 PDF) | 'quote2'(옥션 엑셀) : 파일을 base64 로 (없으면 ok:false)
 *   status{no, status, note}  → 상태(접수·검증통과·확인필요·반려·결제완료)·사유를 적는다
 */
/** «설정» B2: 결제용 컴퓨터가 접수함을 읽을 때 쓰는 열쇠 (선생님들께 알리지 않는다) */
function _ensureKey(cfg) {
  if (String(cfg.getRange('B2').getValue()).trim()) return;
  var k = '';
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
    var sh = ss.getSheetByName('접수');
    var n = sh.getLastRow() - 1;
    var rows = n > 0 ? sh.getRange(2, 1, n, COL.QUOTE2).getValues() : [];
    var find = function (no) { for (var i = 0; i < rows.length; i++) if (String(rows[i][0]) === String(no)) return i; return -1; };
    var tz = 'Asia/Seoul';

    if (req.action === 'list') {
      var list = [];
      rows.forEach(function (r) {
        var st = r[COL.STATUS - 1];
        if ((st === '접수' || st === '검증통과' || st === '확인필요') && r[COL.PUNUI - 1]) {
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
      if (['접수', '검증통과', '확인필요', '반려', '결제완료'].indexOf(req.status) < 0) return out({ ok: false, error: '상태 값 오류' });
      var row = j + 2;
      sh.getRange(row, COL.STATUS).setValue(req.status);
      sh.getRange(row, COL.NOTE).setValue(_safe(String(req.note || '').slice(0, 500)));
      var fin = req.status === '반려' || req.status === '결제완료';
      sh.getRange(row, COL.DONE).setValue(fin ? new Date() : '');
      return out({ ok: true });
    }
    return out({ ok: false, error: '알 수 없는 요청' });
  } catch (err) {
    return out({ ok: false, error: String(err && err.message || err) });
  } finally { lock.releaseLock(); }
}
