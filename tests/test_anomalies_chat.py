"""Anomaly detector + chatbot tests (synthetic data; mocked LLM)."""
import numpy as np
import pandas as pd
import pytest

from app import chat_tools, chatbot
from ml import anomalies as an
from tests.test_forecast import synthetic


def test_heatwave_detected_and_flagged_as_indicator():
    df = synthetic(120, (1,))   # event must be <5% of history or it contaminates the p95 threshold
    df["temperature_c"] = 30 + 5 * np.sin(2 * np.pi * (df["observed_at"].dt.hour - 9) / 24)  # no trend
    df.loc[(df["observed_at"] >= "2026-02-10") & (df["observed_at"] < "2026-02-14"), "temperature_c"] += 15
    ev = an.detect_heatwaves(df, "UTC")
    assert len(ev) >= 3 and all("not an official warning" in e["description"] for e in ev)
    assert {e["event_at"].day for e in ev} >= {10, 11, 12, 13}


def test_no_false_heatwave_on_normal_data():
    assert an.detect_heatwaves(synthetic(60, (1,)).assign(temperature_c=lambda d: 30.0), "UTC") == []


def test_heavy_rain_and_air_quality():
    df = synthetic(10, (1,))
    df.loc[100, "precipitation_mm"] = 25
    assert any(e["method"] == "rain_rate" for e in an.detect_heavy_rain(df))
    df["pm2_5"] = 10.0
    df.loc[50:120, "pm2_5"] = 80.0
    assert an.detect_air_quality(df)


def test_temp_jump():
    df = synthetic(30, (1,))
    df.loc[400:, "temperature_c"] -= 20
    assert any(e["method"] == "temp_change_mad" for e in an.detect_temp_changes(df))


def test_save_anomalies_idempotent(pg):
    pg.execute("INSERT INTO locations (name,country,country_code,latitude,longitude,timezone) VALUES ('X','Y','IN',1,1,'UTC')")
    ev = an.detect_heavy_rain(synthetic(5, (1,)).assign(precipitation_mm=lambda d: d["precipitation_mm"].mask(d.index == 30, 30.0)))
    ev = pd.DataFrame(ev, columns=an.COLS)
    assert an.save_anomalies(ev) == len(ev) > 0
    an.save_anomalies(ev)
    assert pg.execute("SELECT count(*) FROM anomaly_events").fetchone()[0] == len(ev)


@pytest.mark.parametrize("bad", ["", "a", "Chennai; DROP TABLE locations;--", "x" * 200])
def test_city_validation_blocks_injection(pg, bad):
    assert "error" in chat_tools.call_tool("get_current_weather", {"city": bad})


def test_unknown_tool_and_missing_city(pg):
    assert "error" in chat_tools.call_tool("run_sql", {"q": "select 1"})
    assert "not in the database" in chat_tools.call_tool("get_current_weather", {"city": "Atlantis"})["error"]


def test_chatbot_uses_tool_data_only(pg, chennai):
    from etl.location_storage import save_location
    lid = save_location(chennai)
    pg.execute("INSERT INTO weather_observations (location_id, observed_at, source, temperature_c) VALUES (%s, now() - interval '1 hour', 'test', 31.4)", (lid,))
    seen = {}
    def fake_llm(messages):
        if messages[-1]["role"] == "user":
            return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_current_weather", "arguments": {"city": "Chennai"}}}]}
        seen["tool_msg"] = messages[-1]["content"]
        return {"role": "assistant", "content": "Chennai is 31.4C."}
    answer, trace = chatbot.ask("What is the weather in Chennai?", chat_fn=fake_llm)
    assert "31.4" in seen["tool_msg"] and trace[0]["tool"] == "get_current_weather" and "31.4" in answer


def test_ollama_unreachable_message(monkeypatch):
    monkeypatch.setattr(chatbot, "OLLAMA_URL", "http://127.0.0.1:1")
    with pytest.raises(RuntimeError, match="Ollama"):
        chatbot.ollama_chat([{"role": "user", "content": "hi"}])


def test_get_7day_forecast_tool(pg, chennai):
    from etl.location_storage import save_location
    lid = save_location(chennai)
    assert "error" in chat_tools.call_tool("get_7day_forecast", {"city": "Chennai"})
    pg.execute("INSERT INTO model_predictions (location_id, valid_at, target, model_name, model_version, prediction, lower_bound, upper_bound) VALUES (%s, now() + interval '1 day', 'temperature_max_c', 'xgboost_daily_7d', 'v1', 33.5, 31.0, 36.0)", (lid,))
    out = chat_tools.call_tool("get_7day_forecast", {"city": "Chennai"})
    assert len(out["weatheriq_7d_max_temp"]) == 1 and out["weatheriq_7d_max_temp"][0]["prediction"] == 33.5
