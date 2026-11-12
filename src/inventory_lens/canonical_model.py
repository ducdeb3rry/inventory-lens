"""The Canonical Model every Data Source is mapped into, and the dictionaries that Field
Mapping uses to suggest which column supplies each field.

Headers and movement codes are compared after `normalized`: lower case, Vietnamese
diacritics removed (đ becomes d), camelCase split, and punctuation treated as spaces, so
"Mã hàng", "ma_hang" and "MaHang" are all "ma hang".
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# What a field's values must be: any text, a number, a whole number, or a date.
TEXT, NUMBER, INTEGER, DATE = "text", "number", "integer", "date"

MOVEMENT_TYPES = ("receipt", "pick", "internal_move", "adjustment", "return")


@dataclass(frozen=True)
class Field:
    kind: str
    synonyms: tuple[str, ...]


@dataclass(frozen=True)
class Part:
    required: tuple[str, ...]
    optional: tuple[str, ...]

    @property
    def fields(self) -> tuple[str, ...]:
        return self.required + self.optional


# An Item is identified by its Client together with its item code.
ITEM_IDENTITY = ("client", "item_code")

PARTS = {
    "item_master": Part(
        required=ITEM_IDENTITY,
        optional=("description", "category", "unit_cost", "unit_price", "unit_of_measure",
                  "length", "width", "height", "weight", "handling_attributes"),
    ),
    "movements": Part(
        required=("date", *ITEM_IDENTITY, "quantity", "movement_type"),
        optional=("order_ref", "order_line", "site", "location", "value"),
    ),
    "stock_snapshots": Part(
        required=("date", *ITEM_IDENTITY, "quantity"),
        optional=("site", "location"),
    ),
    "locations": Part(required=("location",), optional=("storage_zone",)),
}

FIELDS = {
    "client": Field(TEXT, (
        "client", "client code", "client id", "client name", "customer", "customer code",
        "customer id", "customer name", "owner", "owner code", "owner id", "depositor",
        "principal", "storer", "storer key",
        "chu hang", "ma chu hang", "ten chu hang", "khach hang", "ma khach hang",
        "ten khach hang", "ma kh", "ma chu",
    )),
    "item_code": Field(TEXT, (
        "item code", "item", "item no", "item number", "item id", "itemcode", "sku",
        "sku code", "sku id", "sku no", "material", "material code", "material number",
        "material no", "product code", "product id", "product no", "part number", "part no",
        "article", "article code", "article number",
        "ma hang", "ma hang hoa", "ma san pham", "ma sp", "ma vat tu", "ma vt", "ma",
    )),
    "description": Field(TEXT, (
        "description", "desc", "item description", "item name", "product name",
        "product description", "sku description", "sku name", "material description", "name",
        "ten hang", "ten hang hoa", "ten san pham", "ten sp", "ten vat tu", "mo ta",
    )),
    "category": Field(TEXT, (
        "category", "item category", "product category", "group", "item group",
        "product group", "family", "product family", "department",
        "nhom hang", "nhom san pham", "nhom sp", "loai hang", "danh muc", "nganh hang",
    )),
    "unit_cost": Field(NUMBER, (
        "unit cost", "cost", "standard cost", "cost price", "item cost",
        "gia von", "don gia von", "gia nhap",
    )),
    "unit_price": Field(NUMBER, (
        "unit price", "price", "sales price", "selling price", "list price",
        "don gia", "gia ban", "gia",
    )),
    "unit_of_measure": Field(TEXT, (
        "unit of measure", "uom", "base uom", "unit", "base unit", "stock unit",
        "don vi tinh", "dvt", "don vi",
    )),
    "length": Field(NUMBER, ("length", "len", "chieu dai")),
    "width": Field(NUMBER, ("width", "chieu rong")),
    "height": Field(NUMBER, ("height", "chieu cao")),
    "weight": Field(NUMBER, (
        "weight", "gross weight", "net weight", "trong luong", "khoi luong", "can nang",
    )),
    # Physical or regulatory properties that limit where and how an Item may be stored. They
    # are never criticality.
    "handling_attributes": Field(TEXT, (
        "handling attributes", "handling attribute", "handling", "handling class",
        "handling code", "storage condition", "storage conditions", "storage requirement",
        "hazmat", "hazardous", "hazard class", "dangerous goods", "dg class",
        "temperature class", "temperature zone",
        "dieu kien bao quan", "bao quan", "hang nguy hiem",
    )),
    "date": Field(DATE, (
        "date", "movement date", "transaction date", "trans date", "txn date", "posting date",
        "document date", "doc date", "created date", "created at", "pick date", "ship date",
        "receipt date", "timestamp", "snapshot date", "stock date", "as of date",
        "report date",
        "ngay", "ngay chung tu", "ngay giao dich", "ngay xuat nhap", "ngay xuat", "ngay nhap",
        "ngay hach toan", "thoi gian", "ngay ton kho",
    )),
    "quantity": Field(NUMBER, (
        "quantity", "qty", "units", "unit qty", "quantity picked", "picked qty", "qty picked",
        "pick qty", "moved qty", "on hand", "qty on hand", "on hand qty", "quantity on hand",
        "stock qty", "balance qty",
        "so luong", "sl", "so luong xuat", "so luong nhap", "so luong ton", "ton kho", "ton",
    )),
    "movement_type": Field(TEXT, (
        "movement type", "transaction type", "trans type", "txn type", "type", "activity",
        "activity type", "task type", "movement code", "transaction code",
        "loai giao dich", "loai", "ma giao dich", "loai phieu", "loai chung tu", "nghiep vu",
        "loai nghiep vu",
    )),
    "order_ref": Field(TEXT, (
        "order ref", "order reference", "order", "order no", "order number", "order id",
        "sales order", "document no", "document number", "doc no", "reference", "ref",
        "so don hang", "don hang", "ma don hang", "so chung tu", "so phieu", "ma phieu",
    )),
    "order_line": Field(INTEGER, (
        "order line", "line", "line no", "line number", "order line no",
        "dong", "so dong", "dong don hang",
    )),
    # The Site a Movement happened at: a warehouse, distribution center or store, never a
    # bin or slot inside it (that is its location), so no synonym names a bin or location.
    "site": Field(TEXT, (
        "site", "site code", "site id", "site name", "warehouse", "warehouse code",
        "warehouse id", "warehouse name", "wh", "whs", "whse", "dc", "dc code",
        "distribution center", "distribution centre", "facility", "facility code", "store",
        "store code", "store id", "store name", "branch", "branch code", "depot", "plant",
        "kho", "ma kho", "ten kho", "kho hang", "chi nhanh", "ma chi nhanh", "cua hang",
        "ma cua hang",
    )),
    "location": Field(TEXT, (
        "location", "loc", "bin", "bin location", "location code", "slot",
        "vi tri", "ma vi tri",
    )),
    "value": Field(NUMBER, (
        "value", "amount", "line value", "extended value", "gia tri", "thanh tien",
    )),
    "storage_zone": Field(TEXT, ("storage zone", "zone", "area", "khu", "khu vuc")),
}

# WMS movement codes, compared without spaces, and the Movement Type each one suggests.
MOVEMENT_CODES = {
    "pick": (
        "pick", "pk", "pck", "picking", "picked", "ship", "shipment", "shipping", "sale",
        "sales", "issue", "gi", "out", "outbound", "despatch", "dispatch",
        "xuat", "xuatkho", "xuatban", "xk",
        "601",  # SAP: goods issue for delivery
    ),
    "receipt": (
        "rcv", "rcpt", "rec", "recv", "receive", "received", "receipt", "receiving", "gr",
        "in", "inbound", "asn",
        "nhap", "nhapkho", "nk",
        "101",  # SAP: goods receipt
    ),
    "internal_move": (
        "move", "mv", "mov", "transfer", "trf", "xfer", "relocation", "reloc", "replen",
        "replenishment", "putaway",
        "chuyen", "chuyenkho", "dieuchuyen",
        "301", "311",  # SAP: transfer postings
    ),
    "adjustment": (
        "adj", "adjust", "adjustment", "cc", "count", "cyclecount", "stocktake", "writeoff",
        "dieuchinh", "kiemke",
        "701", "702", "711", "712",  # SAP: physical inventory differences
    ),
    "return": (
        "ret", "rtn", "return", "returns", "ra", "rma", "custreturn",
        "trahang", "hoantra", "hangtra", "nhaptra",
        "651", "653",  # SAP: customer returns
    ),
}
_CODE_TYPES = {code: type_ for type_, codes in MOVEMENT_CODES.items() for code in codes}


def normalized(text: str) -> str:
    # Diacritics go first, so that a camelCase header such as "MãHàng" splits as "MaHang".
    decomposed = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    plain = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", plain).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def header_match(header: str, field: str) -> str | None:
    """'exact' if `header` is one of the field's synonyms, 'partial' if it contains a
    synonym of several words as consecutive words, else None. A one-word synonym only
    matches exactly, so that "item description" is not taken for an item code."""
    words = normalized(header).split()
    found = None
    for synonym in FIELDS[field].synonyms:
        wanted = synonym.split()
        if words == wanted:
            return "exact"
        if len(wanted) > 1 and any(
            words[start:start + len(wanted)] == wanted for start in range(len(words))
        ):
            found = "partial"
    return found


def movement_type_of(code: str) -> str | None:
    """The Movement Type a WMS movement code suggests, if the dictionary knows it."""
    return _CODE_TYPES.get(normalized(code).replace(" ", ""))
