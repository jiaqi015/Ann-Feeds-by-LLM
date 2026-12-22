"""The model may advise future simulations. It cannot activate a live experiment."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import pytest

from anzhu.api import traffic as site
from anzhu.feed import traffic, daily
from anzhu.shared.traffic import compare
from test_daily import setup, Trial


CARD = {"event_id": "house", "title": "复看待定", "lead": "先等报价", "analysis": "建议先测量",
        "questions": [["如何测量", "只给评审看"]]}


class Panel:
    def __init__(self):
        self.packets = []

    def ask(self, stage, prompt, data, schema):
        self.packets.append(data)
        assert "只给评审看" not in str(data) and "arm" not in data
        choice = "改变" if data["正文"][0] == CARD["analysis"] else "读完"
        return dict.fromkeys(data["虚拟业主"], choice)


def test_balanced_blind_replication_and_hold():
    model = Panel()
    r, state = traffic.run_panel(model, [CARD], "d1", {})
    assert len(model.packets) == 8
    assert len({u["unit"] for u in r["units"]}) == 96
    profiles = [Counter(tuple(u["profile"].items()) for u in r["units"] if u["arm"] == arm)
                for arm in traffic.LAYOUTS]
    assert profiles[0] == profiles[1]
    assert r["result"]["winner"] == "advice" and state["layout"] == "progress"
    duplicate, _ = traffic.run_panel(model, [CARD], "d2", {"traffic": state})
    assert not duplicate["promoted"]
    result, next_state = traffic.run_panel(model, [dict(CARD, lead="还没出报价")], "d2", {"traffic": state})
    assert result["promoted"] and next_state["layout"] == "advice"
    empty, again = traffic.run_panel(None, [], "d3", {"traffic": next_state})
    assert "units" not in empty and again["layout"] == "advice"
    groups = deepcopy(r["groups"])
    groups["advice"]["confused"] = 1
    assert compare(groups)["winner"] is None
    groups["advice"]["assigned"] = 8
    with pytest.raises(ValueError):
        compare(groups)
    groups = deepcopy(r["groups"])
    groups["progress"] = {k: min(v, 8) for k, v in groups["progress"].items()}
    assert compare(groups)["winner"] is None


def test_incomplete_panel_must_not_promote():
    class Broken(Panel):
        def ask(self, *args):
            if self.packets:
                return {"fake": "改变"}
            return super().ask(*args)

    info, state = traffic.run_panel(Broken(), [CARD], "d", {})
    assert "error" in info and "units" not in info and not state["pending"]


def test_exercise_preserves_evidence_and_no_delivery(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    summary = daily.generate(tmp_path, source, now, lambda _: Trial(), 1)
    run = daily.read(tmp_path / summary["day"] / "run.json")
    info = run["rsi"]["traffic"]
    assert not summary["published"] and "units" not in summary["traffic"]
    assert len(info["units"]) == 96 and info["result"]["winner"] is None
    assert "v000" not in str(run["source_records"])
    assert "虚拟业主" in (tmp_path / summary["day"] / "index.html").read_text()


def test_live_gating_and_private_aggregate(monkeypatch, tmp_path):
    post = dict(id="t1", q=[{}], lead="要等报价", analysis="先核实")
    content = {"posts": [post]}
    monkeypatch.delenv("ANZU_TRAFFIC_PERCENT", raising=False)
    monkeypatch.setenv("ANZU_TRAFFIC_POST", "t1")
    assert site.config(content) is None
    monkeypatch.setenv("ANZU_TRAFFIC_PERCENT", "100")
    assert site.config({"posts": [dict(post, meta={"source_mode": "simulated"})]}) is None
    cfg = site.config(content)
    data = dict(experiment=cfg["id"], browser="f"*32)
    path = tmp_path / site.STORE
    def send(event):
        return site.record(path, cfg, dict(data, event=event))

    for event in ("read", "followup", "decision"):
        with pytest.raises(ValueError):
            send(event)
    enrollment = send("join")
    assert send("join") == enrollment and enrollment["arm"] in site.LAYOUTS
    with pytest.raises(ValueError):
        site.record(path, cfg, dict(data, event="read", arm="progress"))
    with pytest.raises(ValueError):
        site.record(path, site.config({"posts": [dict(post, analysis="变更")]}), dict(data, event="join"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(send, ["exposed"]*8))
    send("read")
    send("click")
    send("followup")
    send("decision")
    send("unchanged")
    report = site.report(path, cfg["id"])
    group = report["groups"][enrollment["arm"]]
    assert group["assigned"] == group["exposed"] == group["followup"] == group["respondents"] == 1
    assert group["decision"] == 0 and report["result"]["winner"] is None
    assert data["browser"].encode() not in path.read_bytes()
    send("leave")
    assert not any(g["assigned"] for g in site.report(path, cfg["id"])["groups"].values())


def test_missing_or_disabled_experiment_and_tiny_sample(monkeypatch, tmp_path):
    content = {"posts": [dict(id="approved", q=[{}], lead="进展", analysis="建议")]}
    monkeypatch.delenv("ANZU_TRAFFIC_POST", raising=False)
    monkeypatch.setenv("ANZU_TRAFFIC_PERCENT", "100")
    assert site.config(content) is None
    monkeypatch.setenv("ANZU_TRAFFIC_POST", "approved")
    monkeypatch.setenv("ANZU_TRAFFIC_PERCENT", "0")
    assert site.config(content) is None
    monkeypatch.setenv("ANZU_TRAFFIC_PERCENT", "1")
    cfg = site.config(content)
    excluded = next(f"{i:032x}" for i in range(100) if not site.bucket(cfg, f"{i:032x}")[1])
    path = tmp_path / site.STORE
    assert site.record(path, cfg, dict(experiment=cfg["id"], browser=excluded, event="join")) == {"arm": None}
    assert not path.exists()
    assert site.report(path, cfg["id"])["result"]["winner"] is None


def test_only_identical_versions_can_calibrate(tmp_path, monkeypatch):
    from anzhu.shared.traffic import calibration
    monkeypatch.setenv("ANZU_TRAFFIC_POST", "p")
    monkeypatch.setenv("ANZU_TRAFFIC_PERCENT", "100")
    post = {"id": "p", "q": [{"ask": "如何测量"}], "title": CARD["title"],
            "lead": CARD["lead"], "analysis": CARD["analysis"]}
    config = site.config({"posts": [post]})
    live = site.report(tmp_path / site.STORE, config["id"])
    panel = traffic.simulate(Panel(), CARD, "day")
    assert calibration(panel, live)["status"] == "反馈不足"
    with pytest.raises(ValueError):
        calibration(panel, dict(live, content_id="different"))
    with pytest.raises(ValueError):
        calibration(panel, panel)
    for g in live["groups"].values():
        g.update(assigned=100, exposed=100, read=100, respondents=20, decision=10, adopt=10)
    comparison = calibration(panel, live)
    assert comparison["decision_rate_gap"]["progress"] == .1
    assert not comparison["auto_publish"]
    assert "ppi_plusplus" in comparison and 0.0 <= comparison["ppi_plusplus"]["lambda"] <= 1.0


def test_paired_mcnemar_sensitivity_and_parallel_safe_panel():
    import threading
    from anzhu.shared.traffic import calibration, totals

    rows = []
    for pid in range(48):
        p_dec = pid < 3
        a_dec = pid < 12  # 3 both True, 9 discordant in favor of advice, 0 in favor of progress => p = 2/512 < 0.05
        rows.append(dict(unit=f"v{2*pid:03}", pair_id=pid, arm="progress",
                         exposed=True, read=True, click=True, followup=False,
                         adopt=p_dec, decision=p_dec, confused=False))
        rows.append(dict(unit=f"v{2*pid+1:03}", pair_id=pid, arm="advice",
                         exposed=True, read=True, click=True, followup=False,
                         adopt=a_dec, decision=a_dec, confused=False))
    groups = totals(rows)
    # Unpaired Wilson 95% intervals overlap for 3/48 vs 12/48, whereas matched-pair McNemar separates cleanly.
    assert compare(groups)["winner"] is None
    paired_res = compare(groups, rows)
    assert paired_res["winner"] == "advice"
    assert paired_res["paired"]["discordant"] == {"advice": 9, "progress": 0}
    assert paired_res["sequential"]["guarded"] and paired_res["sequential"]["e_value"] > 1.0

    class ConcurrentPanel(Panel):
        parallel_safe = True

        def __init__(self):
            super().__init__()
            self._lock = threading.Lock()
            self.threads = set()

        def ask(self, stage, prompt, data, schema):
            with self._lock:
                self.threads.add(threading.get_ident())
                self.packets.append(data)
            choice = "改变" if data["正文"][0] == CARD["analysis"] else "读完"
            return dict.fromkeys(data["虚拟业主"], choice)

    cmodel = ConcurrentPanel()
    sim = traffic.simulate(cmodel, CARD, "day-parallel")
    assert len(cmodel.packets) == 8 and sim["result"]["winner"] == "advice"
    obs = {
        "mode": "browser",
        "content_id": sim["content_id"],
        "groups": {
            "progress": dict(assigned=100, exposed=100, read=90, click=40, followup=10, adopt=12, decision=5, confused=0, respondents=25),
            "advice": dict(assigned=100, exposed=100, read=92, click=45, followup=12, adopt=24, decision=18, confused=0, respondents=28),
        },
    }
    cal = calibration(sim, obs)
    assert cal["ppi_plusplus"]["lambda"] > 0 and cal["ppi_plusplus"]["ate"] > 0
