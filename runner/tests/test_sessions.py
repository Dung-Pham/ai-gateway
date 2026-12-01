import os
import time

from conftest import calls

SID = "0b1f6d3e-5a2c-4e7a-9d10-3c5e8a7b9f21"
SID2 = "1c2f6d3e-5a2c-4e7a-9d10-3c5e8a7b9f22"
REQ = {"request_id": "req_s1", "capability": "text", "model": "haiku", "system": "HE-THONG-DAI", "user": "Viết bài"}


def run(svc, action, sid=SID, **over):
    return svc.execute({**REQ, "session": {"id": sid, "action": action}, **over})


def sdir(svc, sid=SID):
    return os.path.join(svc.cfg.work_root, "sessions", sid)


def test_phien_moi_luu_phien_va_dung_session_id(make_service):
    svc = make_service("claude")
    code, b = run(svc, "new")
    assert code == 200 and b["ok"] and b["session"] == {"id": SID}
    a = calls(svc)[0]["argv"]
    assert "--no-session-persistence" not in a and a[a.index("--session-id") + 1] == SID
    assert "--system-prompt=HE-THONG-DAI" in a
    assert os.path.isdir(sdir(svc)) and os.stat(sdir(svc)).st_mode & 0o777 == 0o700
    # cờ cứng hóa vẫn còn đủ
    for flag in ("--strict-mcp-config", "--disable-slash-commands"):
        assert flag in a
    assert a[a.index("--tools") + 1] == ""


def test_tiep_tuc_phien_dung_lai_system_da_luu_va_resume(make_service):
    svc = make_service("claude")
    run(svc, "new")
    code, b = run(svc, "resume", system="", user="Chỉ sửa mục 2")
    assert code == 200 and b["ok"]
    a = calls(svc)[1]["argv"]
    assert a[a.index("--resume") + 1] == SID and "--session-id" not in a and "--no-session-persistence" not in a
    assert "--system-prompt=HE-THONG-DAI" in a, "lượt sau phải dùng đúng lời nhắc hệ thống đã lưu"


def test_tiep_tuc_phien_khong_ton_tai_thi_session_not_found(make_service):
    svc = make_service("claude")
    code, b = run(svc, "resume")
    assert code == 200 and not b["ok"] and b["error_class"] == "session_not_found"
    assert calls(svc) == [], "không gọi CLI khi phiên không còn"


def test_dong_phien_xoa_thu_muc(make_service):
    svc = make_service("claude")
    run(svc, "new")
    code, b = svc.execute({"session": {"id": SID, "action": "close"}})
    assert code == 200 and b["ok"] and not os.path.exists(sdir(svc))


def test_phien_moi_loi_thi_khong_giu_lai(make_service):
    svc = make_service("claude")
    code, b = run(svc, "new", user="@@AUTH")
    assert not b["ok"]
    assert not os.path.exists(sdir(svc))


def test_phien_cu_loi_thi_van_giu(make_service):
    svc = make_service("claude")
    run(svc, "new")
    code, b = run(svc, "resume", user="@@LIMIT")
    assert not b["ok"] and os.path.isdir(sdir(svc)), "lỗi tạm thời không được làm mất lịch sử phiên"


def test_id_phien_khong_hop_le_va_adapter_khong_ho_tro(make_service):
    svc = make_service("claude")
    code, b = svc.execute({**REQ, "session": {"id": "../../etc", "action": "new"}})
    assert code == 400 and b["error_class"] == "bad_request"
    code, b = svc.execute({**REQ, "session": {"id": SID, "action": "xoa"}})
    assert code == 400
    code, b = make_service("grok").execute({**REQ, "model": "grok-4.7", "session": {"id": SID, "action": "new"}})
    assert code == 400 and b["error_class"] == "unsupported"


def test_tran_so_phien_va_don_phien_het_han(make_service):
    svc = make_service("claude", session_max=1, session_ttl_s=60)
    assert run(svc, "new")[1]["ok"]
    code, b = run(svc, "new", sid=SID2)
    assert code == 503 and b["error_class"] == "busy"
    assert svc.reap_sessions(now=time.time() + 30) == 0
    assert svc.reap_sessions(now=time.time() + 3600) == 1
    assert not os.path.exists(sdir(svc))
    assert run(svc, "new", sid=SID2)[1]["ok"], "dọn xong thì có chỗ cho phiên mới"


def test_khong_co_phien_thi_van_nhu_cu_va_thu_muc_tam_sach(make_service):
    svc = make_service("claude")
    code, b = svc.execute(dict(REQ))
    assert b["ok"] and "session" not in b
    assert "--no-session-persistence" in calls(svc)[0]["argv"]
    assert not os.path.isdir(os.path.join(svc.cfg.work_root, "sessions"))
