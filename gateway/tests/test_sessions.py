from conftest import KEY_A

SID = "0b1f6d3e-5a2c-4e7a-9d10-3c5e8a7b9f21"


def sess_ok(env, label_text="ok"):
    return env.runner.ok(label_text, session={"id": SID})


def test_phien_moi_chuyen_xuong_runner_va_tra_x_session_kem_nhan_tai_khoan(env):
    env.runner.script["claude-01"] = [sess_ok(env)]
    r = env.post(x_session={"id": SID, "action": "new"})
    assert r.status_code == 200
    label = r.headers["x-gateway-account"]
    assert r.json()["x_session"] == {"id": SID, "runner": label}
    payload = env.runner.calls[0][3]
    assert payload["session"] == {"id": SID, "action": "new"}


def test_tiep_tuc_phien_chi_goi_dung_tai_khoan_giu_phien(env):
    env.runner.script["claude-02"] = [sess_ok(env)]
    r = env.post(x_session={"id": SID, "action": "resume", "runner": "claude-02"})
    assert r.status_code == 200 and r.headers["x-gateway-account"] == "claude-02"
    assert all(c[0] == "claude-02" for c in env.runner.calls)


def test_tai_khoan_giu_phien_khong_kha_dung_thi_409_session_lost_khong_doi_tai_khoan(env):
    env.runner.script["claude-02"] = [env.runner.fail("rate_limited", quota={"five_hour": {"resets_at": 1_795_088_400}})]
    r = env.post(x_session={"id": SID, "action": "resume", "runner": "claude-02"})
    assert r.status_code == 429, "bị giới hạn thì báo giới hạn, không âm thầm gửi sang tài khoản khác (mất lịch sử)"
    assert [c[0] for c in env.runner.calls] == ["claude-02"]
    r = env.post(x_session={"id": SID, "action": "resume", "runner": "claude-99"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "session_lost"


def test_runner_bao_phien_khong_con_thi_409(env):
    env.runner.script["claude-01"] = [env.runner.fail("session_not_found")]
    r = env.post(x_session={"id": SID, "action": "resume", "runner": "claude-01"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "session_lost"


def test_x_session_sai_dinh_dang_bi_tu_choi(env):
    for bad in ({"id": "abc", "action": "new"}, {"id": SID, "action": "xoa"}, {"id": SID, "action": "resume"}, {"id": SID, "action": "resume", "runner": "../x"}, "text"):
        assert env.post(x_session=bad).status_code == 400


def test_phien_chi_ho_tro_claude(env):
    assert env.post(model="grok:grok-4.7", x_session={"id": SID, "action": "new"}).status_code in (501, 403, 404)


def test_khong_x_session_thi_nhu_cu_va_khong_tra_x_session(env):
    r = env.post()
    assert r.status_code == 200 and "x_session" not in r.json()
    assert "session" not in env.runner.calls[0][3]


def test_dong_phien_goi_runner_dung_nhan(env):
    r = env.client.delete(f"/v1/sessions/{SID}?runner=claude-01", headers={"Authorization": f"Bearer {KEY_A}"})
    assert r.status_code == 200 and r.json() == {"closed": True}
    assert env.runner.calls[-1][0] == "claude-01" and env.runner.calls[-1][3]["session"] == {"id": SID, "action": "close"}
    assert env.client.delete("/v1/sessions/xxx?runner=claude-01", headers={"Authorization": f"Bearer {KEY_A}"}).status_code == 400
    assert env.client.delete(f"/v1/sessions/{SID}?runner=claude-77", headers={"Authorization": f"Bearer {KEY_A}"}).json() == {"closed": False}
