import pytest

pytest.importorskip("azure.functions")
pytest.importorskip("azure.durable_functions")


def test_all_functions_are_registered():
    import function_app

    names = {f.get_function_name() for f in function_app.app.get_functions()}
    assert names == {
        "parse_invoice", "start_fetch_events", "fetch_events_orchestrator", "fetch_carrier_orchestrator",
        "fetch_page_activity", "commit_watermark_activity", "match_and_validate_fn", "notify_disputes",
    }
