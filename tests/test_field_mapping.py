from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import Engine, acknowledged_workspace
from synthetic import generate

pytestmark = pytest.mark.anyio


async def _registered(engine: Engine, tmp_path: Path, organization: str) -> str:
    generated = generate(organization, tmp_path / "data", seed=1)
    workspace = await acknowledged_workspace(engine, tmp_path)
    for name, path in generated.data_sources.items():
        await engine.call("register_data_source", workspace=workspace, path=str(path), name=name)
    return workspace


def _best(suggestion: dict[str, Any], data_source: str) -> tuple[str | None, dict[str, str]]:
    """The likely part and the best candidate column for each field of one Data Source."""
    (found,) = [entry for entry in suggestion["data_sources"] if entry["name"] == data_source]
    best = {field: candidates[0]["column"] for field, candidates in found["candidates"].items()}
    return found["likely_part"], best


async def test_field_candidates_are_suggested_for_english_headers(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "clean-baseline-3pl")

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)

    assert _best(suggestion, "item_master") == ("item_master", {
        "client": "client",
        "item_code": "item_code",
        "description": "description",
        "category": "category",
        "unit_cost": "unit_cost",
    })
    assert _best(suggestion, "movements") == ("movements", {
        "date": "movement_date",
        "client": "client",
        "item_code": "item_code",
        "movement_type": "movement_type",
        "quantity": "quantity",
        "order_ref": "order_ref",
        "order_line": "order_line",
    })


async def test_field_candidates_are_suggested_for_vietnamese_headers(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "vietnamese-headers")

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)

    assert _best(suggestion, "danh_muc_hang") == ("item_master", {
        "client": "Chủ hàng",
        "item_code": "Mã hàng",
        "description": "Tên hàng",
        "category": "Nhóm hàng",
        "unit_of_measure": "Đơn vị tính",
        "unit_price": "Đơn giá",
    })
    assert _best(suggestion, "giao_dich_kho") == ("movements", {
        "date": "Ngày chứng từ",
        "client": "Chủ hàng",
        "item_code": "Mã hàng",
        "movement_type": "Loại giao dịch",
        "quantity": "Số lượng",
        "order_ref": "Số đơn hàng",
        "order_line": "Dòng",
    })


async def test_the_movement_type_candidate_carries_its_codes_with_suggested_movement_types(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "vietnamese-headers")

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)

    (movements,) = [e for e in suggestion["data_sources"] if e["name"] == "giao_dich_kho"]
    best = movements["candidates"]["movement_type"][0]
    # The organization's spec: 1,200 XUAT, 150 NHAP, 40 CHUYEN, 6 DIEUCHINH, 4 TRAHANG.
    assert best["codes"] == [
        {"code": "XUAT", "rows": 1200, "movement_type": "pick"},
        {"code": "NHAP", "rows": 150, "movement_type": "receipt"},
        {"code": "CHUYEN", "rows": 40, "movement_type": "internal_move"},
        {"code": "DIEUCHINH", "rows": 6, "movement_type": "adjustment"},
        {"code": "TRAHANG", "rows": 4, "movement_type": "return"},
    ]


VIETNAMESE_MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "danh_muc_hang",
        "columns": {
            "client": "Chủ hàng",
            "item_code": "Mã hàng",
            "description": "Tên hàng",
            "category": "Nhóm hàng",
            "unit_of_measure": "Đơn vị tính",
            "unit_price": "Đơn giá",
        },
    },
    "movements": {
        "data_source": "giao_dich_kho",
        "columns": {
            "date": "Ngày chứng từ",
            "client": "Chủ hàng",
            "item_code": "Mã hàng",
            "movement_type": "Loại giao dịch",
            "quantity": "Số lượng",
            "order_ref": "Số đơn hàng",
            "order_line": "Dòng",
        },
        "movement_types": {
            "XUAT": "pick",
            "NHAP": "receipt",
            "CHUYEN": "internal_move",
            "DIEUCHINH": "adjustment",
            "TRAHANG": "return",
        },
    },
}


async def test_validation_reports_the_date_parse_rate_and_type_conformance_of_each_field(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "vietnamese-headers")

    result = await engine.call(
        "validate_field_mapping", workspace=workspace, mapping=VIETNAMESE_MAPPING
    )

    fields = result["evidence"]["parts"]["movements"]["fields"]
    # The organization's spec: 7 of the 1,400 dates are "chưa rõ"; 1,393 / 1,400 = 0.995.
    assert fields["date"] == {
        "column": "Ngày chứng từ",
        "type": "text",
        "missing_rate": 0.0,
        "type_conformance": 0.995,
        "date_parse_rate": 0.995,
        "date_format": "%d/%m/%Y",
    }
    assert fields["quantity"] == {
        "column": "Số lượng",
        "type": "integer",
        "missing_rate": 0.0,
        "type_conformance": 1.0,
    }
    assert result["evidence"]["parts"]["movements"]["rows"] == 1400


# Hand-checkable: qty has 4 values, 1 of which ("n/a") is not a number; 3 / 4 = 0.75.
# 4 of the 5 days are dates (4 / 5 = 0.8), and each is 12 or less in both day and month,
# so they read as mm/dd/yyyy just as well.
AMBIGUOUS_CSV = (
    "day,client,sku,kind,qty\n"
    "01/02/2025,ACME,A1,PICK,5\n"
    "03/04/2025,ACME,A2,PICK,n/a\n"
    "05/06/2025,ACME,A1,PICK,7\n"
    "unknown,ACME,A3,PICK,\n"
    "09/10/2025,ACME,A1,PICK,2\n"
)
AMBIGUOUS_MAPPING: dict[str, Any] = {
    "movements": {
        "data_source": "moves",
        "columns": {"date": "day", "client": "client", "item_code": "sku",
                    "movement_type": "kind", "quantity": "qty"},
        "movement_types": {"PICK": "pick"},
    }
}


async def _ambiguous(engine: Engine, tmp_path: Path) -> str:
    csv_path = tmp_path / "moves.csv"
    csv_path.write_text(AMBIGUOUS_CSV)
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))
    return workspace


async def test_a_column_that_does_not_fit_its_field_is_reported_with_its_low_conformance(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _ambiguous(engine, tmp_path)

    result = await engine.call(
        "validate_field_mapping", workspace=workspace, mapping=AMBIGUOUS_MAPPING
    )

    fields = result["evidence"]["parts"]["movements"]["fields"]
    assert fields["quantity"] == {
        "column": "qty",
        "type": "text",
        "missing_rate": 0.2,
        "type_conformance": 0.75,
    }
    assert fields["date"] == {
        "column": "day",
        "type": "text",
        "missing_rate": 0.0,
        "type_conformance": 0.8,
        "date_parse_rate": 0.8,
        "date_format": "%d/%m/%Y",
        "also_parses_as": ["%m/%d/%Y"],
    }


async def test_the_analyst_can_settle_how_an_ambiguous_date_column_is_read(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _ambiguous(engine, tmp_path)
    mapping = {"movements": {**AMBIGUOUS_MAPPING["movements"], "date_format": "%m/%d/%Y"}}

    result = await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)

    assert result["evidence"]["parts"]["movements"]["fields"]["date"] == {
        "column": "day",
        "type": "text",
        "missing_rate": 0.0,
        "type_conformance": 0.8,
        "date_parse_rate": 0.8,
        "date_format": "%m/%d/%Y",
    }


async def test_validation_reports_how_many_movements_have_a_mapped_movement_type(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "vietnamese-headers")
    movements = dict(VIETNAMESE_MAPPING["movements"])
    # TRAHANG (4 rows) is left unmapped, and HUY is mapped but never occurs.
    movements["movement_types"] = {
        "XUAT": "pick", "NHAP": "receipt", "CHUYEN": "internal_move",
        "DIEUCHINH": "adjustment", "HUY": "adjustment",
    }

    result = await engine.call(
        "validate_field_mapping", workspace=workspace,
        mapping={**VIETNAMESE_MAPPING, "movements": movements},
    )

    # 1,396 of the 1,400 Movements have a mapped code.
    assert result["evidence"]["parts"]["movements"]["movement_types"] == {
        "coverage": 0.997143,
        "codes": [
            {"code": "XUAT", "rows": 1200, "movement_type": "pick"},
            {"code": "NHAP", "rows": 150, "movement_type": "receipt"},
            {"code": "CHUYEN", "rows": 40, "movement_type": "internal_move"},
            {"code": "DIEUCHINH", "rows": 6, "movement_type": "adjustment"},
            {"code": "TRAHANG", "rows": 4, "movement_type": None},
        ],
        "unused": ["HUY"],
    }


async def test_validation_reports_join_coverage_between_movements_and_the_item_master(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "vietnamese-headers")

    result = await engine.call(
        "validate_field_mapping", workspace=workspace, mapping=VIETNAMESE_MAPPING
    )

    # The organization's spec: 14 of the 1,400 Movements (1,386 / 1,400 = 0.99) are for 2
    # item codes missing from the Item Master; the other 50 Items all move (50 / 52).
    assert result["evidence"]["join_coverage"] == {
        "movements": {
            "row_coverage": 0.99,
            "item_coverage": 0.961538,
            "missing_items": 2,
            "missing_examples": [
                {"client": "ANPHAT", "item_code": "AP-901", "rows": 8},
                {"client": "BINHMINH", "item_code": "BM-901", "rows": 6},
            ],
        }
    }
    assert result["evidence"]["shared_item_codes"] == {"count": 0, "examples": []}


SHARED_MAPPING: dict[str, Any] = {
    "item_master": {
        "data_source": "sku_list",
        "columns": {"client": "Customer", "item_code": "SKU", "description": "Description",
                    "category": "Category"},
    },
    "movements": {
        "data_source": "transactions",
        "columns": {"date": "Date", "client": "Customer", "item_code": "SKU",
                    "movement_type": "Type", "quantity": "Qty", "order_ref": "Order No",
                    "order_line": "Line"},
        "movement_types": {"PICK": "pick", "RECEIVE": "receipt"},
    },
}


async def test_items_are_identified_by_client_and_item_code_and_shared_codes_are_reported(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "shared-item-codes")

    result = await engine.call("validate_field_mapping", workspace=workspace, mapping=SHARED_MAPPING)

    evidence = result["evidence"]
    # The organization's spec: the Item Master has 60 Items under 40 item codes, with
    # SKU-0021..0035 shared and SKU-0026..0030 shared by all three Clients. The Movements
    # add BOREAL's SKU-0005, so 16 codes are shared; the first 10 are listed.
    assert evidence["shared_item_codes"] == {
        "count": 16,
        "examples": [
            {"item_code": "SKU-0005", "clients": ["ACME", "BOREAL"]},
            {"item_code": "SKU-0021", "clients": ["ACME", "BOREAL"]},
            {"item_code": "SKU-0022", "clients": ["ACME", "BOREAL"]},
            {"item_code": "SKU-0023", "clients": ["ACME", "BOREAL"]},
            {"item_code": "SKU-0024", "clients": ["ACME", "BOREAL"]},
            {"item_code": "SKU-0025", "clients": ["ACME", "BOREAL"]},
            {"item_code": "SKU-0026", "clients": ["ACME", "BOREAL", "CASCADE"]},
            {"item_code": "SKU-0027", "clients": ["ACME", "BOREAL", "CASCADE"]},
            {"item_code": "SKU-0028", "clients": ["ACME", "BOREAL", "CASCADE"]},
            {"item_code": "SKU-0029", "clients": ["ACME", "BOREAL", "CASCADE"]},
        ],
    }
    # BOREAL's 5 picks of SKU-0005 join on the item code alone, but not on the Item:
    # 1,995 / 2,000 Movements and 60 / 61 Items are in the Item Master.
    assert evidence["join_coverage"]["movements"] == {
        "row_coverage": 0.9975,
        "item_coverage": 0.983607,
        "missing_items": 1,
        "missing_examples": [{"client": "BOREAL", "item_code": "SKU-0005", "rows": 5}],
    }
    assert evidence["items"] == {"count": 61, "max_items": 50_000, "within_item_limit": True}


def _landscape(workspace: str) -> dict[str, Any] | None:
    path = Path(workspace) / "data_landscape.yaml"
    return yaml.safe_load(path.read_text()) if path.exists() else None


async def test_a_field_mapping_reaches_the_data_landscape_only_once_the_analyst_confirms_it(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "shared-item-codes")
    first_guess = {**SHARED_MAPPING, "movements": {
        **SHARED_MAPPING["movements"], "movement_types": {"PICK": "pick"},
    }}
    await engine.call("validate_field_mapping", workspace=workspace, mapping=first_guess)
    # The Analyst corrects it: RECEIVE is a receipt.
    corrected = await engine.call(
        "validate_field_mapping", workspace=workspace, mapping=SHARED_MAPPING
    )
    assert _landscape(workspace) is None

    confirmed = await engine.call("confirm_field_mapping", workspace=workspace)

    assert confirmed["field_mapping"] == SHARED_MAPPING
    stored = _landscape(workspace)
    assert stored is not None
    assert stored["field_mapping"]["mapping"] == SHARED_MAPPING
    assert stored["field_mapping"]["evidence"] == corrected["evidence"]
    sources = yaml.safe_load((Path(workspace) / "data_sources.yaml").read_text())
    assert stored["field_mapping"]["data_sources"] == {
        source["name"]: source["fingerprint"] for source in sources["data_sources"]
    }
    assert "confirmed_at" in stored["field_mapping"]


async def test_confirmation_is_refused_when_no_field_mapping_was_validated(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "shared-item-codes")

    error = await engine.call_error("confirm_field_mapping", workspace=workspace)

    assert "validate_field_mapping" in error
    assert _landscape(workspace) is None


async def test_confirmation_is_refused_when_a_data_source_changed_since_validation(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "shared-item-codes")
    await engine.call("validate_field_mapping", workspace=workspace, mapping=SHARED_MAPPING)
    with (tmp_path / "data" / "transactions.csv").open("a") as stream:
        stream.write("2025-12-31,ACME,SKU-0001,PICK,1,ORD999999,1\n")

    error = await engine.call_error("confirm_field_mapping", workspace=workspace)

    assert "transactions" in error
    assert "changed" in error
    assert _landscape(workspace) is None


def _with_movements(**changes: Any) -> dict[str, Any]:
    return {**SHARED_MAPPING, "movements": {**SHARED_MAPPING["movements"], **changes}}


@pytest.mark.parametrize(("mapping", "reason"), [
    (_with_movements(columns={**SHARED_MAPPING["movements"]["columns"], "quantity": "Units"}),
     "'Units'"),
    (_with_movements(columns={"date": "Date", "client": "Customer", "item_code": "SKU",
                              "quantity": "Qty"}),
     "movement_type"),
    (_with_movements(movement_types={"PICK": "sale"}), "sale"),
    ({"item_master": SHARED_MAPPING["item_master"]}, "Movements"),
])
async def test_a_malformed_field_mapping_is_refused_with_the_reason(
    engine: Engine, tmp_path: Path, mapping: dict[str, Any], reason: str
) -> None:
    workspace = await _registered(engine, tmp_path, "shared-item-codes")

    error = await engine.call_error("validate_field_mapping", workspace=workspace, mapping=mapping)

    assert reason in error
    refusal = await engine.call_error("confirm_field_mapping", workspace=workspace)
    assert "validate_field_mapping" in refusal


async def test_a_refused_correction_leaves_nothing_to_confirm(
    engine: Engine, tmp_path: Path
) -> None:
    workspace = await _registered(engine, tmp_path, "shared-item-codes")
    await engine.call("validate_field_mapping", workspace=workspace, mapping=SHARED_MAPPING)

    await engine.call_error(
        "validate_field_mapping", workspace=workspace,
        mapping=_with_movements(movement_types={"PICK": "sale"}),
    )

    # The Analyst asked for a correction, so the earlier mapping must not be confirmed.
    refusal = await engine.call_error("confirm_field_mapping", workspace=workspace)
    assert "validate_field_mapping" in refusal


async def test_a_column_named_code_does_not_break_suggestions_or_validation(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "moves.csv"
    csv_path.write_text(
        "Date,Customer,Code,Type,Qty\n"
        "2025-01-01,ACME,A1,PICK,5\n"
        "2025-01-02,ACME,A2,RCV,3\n"
    )
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)
    mapping = {"movements": {
        "data_source": "moves",
        "columns": {"date": "Date", "client": "Customer", "item_code": "Code",
                    "movement_type": "Type", "quantity": "Qty"},
        "movement_types": {"PICK": "pick", "RCV": "receipt"},
    }}
    result = await engine.call("validate_field_mapping", workspace=workspace, mapping=mapping)

    assert _best(suggestion, "moves")[1]["movement_type"] == "Type"
    assert result["evidence"]["parts"]["movements"]["movement_types"]["coverage"] == 1.0


async def test_camel_case_vietnamese_headers_are_recognized(
    engine: Engine, tmp_path: Path
) -> None:
    csv_path = tmp_path / "hang.csv"
    csv_path.write_text("ChủHàng,MãHàng,TênHàng\nANPHAT,AP-001,Ấm đun\n", encoding="utf-8")
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))

    suggestion = await engine.call("suggest_field_mapping", workspace=workspace)

    assert _best(suggestion, "hang") == ("item_master", {
        "client": "ChủHàng", "item_code": "MãHàng", "description": "TênHàng",
    })


async def test_dates_the_csv_reader_already_took_as_dates_still_show_an_ambiguous_reading(
    engine: Engine, tmp_path: Path
) -> None:
    # Every date reads as dd/mm/yyyy and as mm/dd/yyyy, so the CSV reader had to pick one.
    csv_path = tmp_path / "moves.csv"
    csv_path.write_text(
        "day,client,sku,kind,qty\n"
        "01/02/2025,ACME,A1,PICK,5\n"
        "03/04/2025,ACME,A2,PICK,1\n"
        "05/06/2025,ACME,A1,PICK,7\n"
    )
    workspace = await acknowledged_workspace(engine, tmp_path)
    await engine.call("register_data_source", workspace=workspace, path=str(csv_path))
    columns = AMBIGUOUS_MAPPING["movements"]["columns"]

    guessed = await engine.call("validate_field_mapping", workspace=workspace, mapping={
        "movements": {**AMBIGUOUS_MAPPING["movements"], "columns": columns},
    })
    settled = await engine.call("validate_field_mapping", workspace=workspace, mapping={
        "movements": {**AMBIGUOUS_MAPPING["movements"], "date_format": "%m/%d/%Y"},
    })

    assert guessed["evidence"]["parts"]["movements"]["fields"]["date"] == {
        "column": "day",
        "type": "date",
        "missing_rate": 0.0,
        "type_conformance": 1.0,
        "date_parse_rate": 1.0,
        "date_format": "%d/%m/%Y",
        "also_parses_as": ["%m/%d/%Y"],
    }
    assert settled["evidence"]["parts"]["movements"]["fields"]["date"]["date_format"] == "%m/%d/%Y"
