"""The text of the app's own screens, in English and Vietnamese, all of it in this file for
review. Each key in VIETNAMESE translates the same key in ENGLISH. Workspace names, folder
paths and what the engine reports (such as a Workspace's step reached, issue #101) are shown
as they are. Analyst, Workspace, Look-back Window, Lifecycle Class, New and Obsolete stay in
English in Vietnamese text, as in the workbooks' Glossary Sheet.

`{name}` marks a value the page fills in, and must appear in both languages."""

from __future__ import annotations

LANGUAGES = ("en", "vi")
DEFAULT_LANGUAGE = "en"

# Terms that stay in English in the Vietnamese text (CONTEXT.md, the issue's decisions).
KEPT_IN_ENGLISH = (
    "Analyst", "Workspace", "Look-back Window", "Lifecycle Class", "New", "Obsolete",
)

ENGLISH: dict[str, str] = {
    "app.title": "Inventory Lens",
    "language.label": "Language",
    "language.en": "English",
    "language.vi": "Tiếng Việt",

    "tab.chat": "Chat",
    "tab.data": "Data",
    "chat.empty": "The chat with Inventory Lens will appear here.",
    "data.empty": (
        "Pending Confirmations, the Workspace's status, Segmentation Runs and Run "
        "Comparisons will appear here."
    ),

    "workspace.heading": "Open a Workspace",
    "workspace.intro": (
        "A Workspace is the folder that holds everything Inventory Lens produces for one "
        "organization, usually the inventory-lens folder in your project folder."
    ),
    "workspace.folder": "Folder",
    "workspace.browse": "Choose folder…",
    "workspace.look": "Look for Workspaces",
    "workspace.looking": "Looking for Workspaces…",
    "workspace.found_one": "1 Workspace found in {folder}.",
    "workspace.found_many": "{count} Workspaces found in {folder}. Choose the one to open.",
    "workspace.found_none": "No Workspace found in {folder} or the folders below it.",
    "workspace.no_folder": "There is no folder at {folder}.",
    "workspace.organization": "Organization",
    "workspace.organization_unknown": "not recorded",
    "workspace.last_activity": "Last activity",
    "workspace.last_activity_none": "none yet",
    "workspace.step_reached": "Step reached",
    "workspace.open": "Open",
    "workspace.not_a_workspace": "There is no Workspace at {path}.",
    "workspace.current": "Workspace",
    "workspace.change": "Change Workspace",

    "create.heading": "New Workspace",
    "create.intro": (
        "Only create a Workspace for an organization that has none yet. Inventory Lens never "
        "creates one unless you ask here."
    ),
    "create.existing": (
        "Workspaces already exist in this folder. To work on one of them, open it above. "
        "Create a new one only for another organization, in a folder next to them."
    ),
    "create.folder": "New Workspace folder",
    "create.organization": "Organization it is for",
    "create.organization_missing": "Give the organization this Workspace is for.",
    "create.folder_missing": "Give the folder for the new Workspace.",
    "create.button": "Create Workspace",
    "create.nested": (
        "A Workspace cannot be created there, because it would be inside or around the "
        "existing Workspace at {path}. Open that one, or choose a folder next to it."
    ),
    "create.already_exists": "There already was a Workspace at {path}. It is now open.",

    "shortcut.offer": "Add Inventory Lens to the Start menu, so you can open it from there?",
    "shortcut.add": "Add to Start menu",
    "shortcut.decline": "Not now",
    "shortcut.created": "Inventory Lens is now in the Start menu.",
    "shortcut.failed": "The Start menu shortcut could not be created: {reason}",

    "error.generic": "Something went wrong: {reason}",
    "footer.version": "Version {version}",
}

VIETNAMESE: dict[str, str] = {
    "app.title": "Inventory Lens",
    "language.label": "Ngôn ngữ",
    "language.en": "English",
    "language.vi": "Tiếng Việt",

    "tab.chat": "Trò chuyện",
    "tab.data": "Dữ liệu",
    "chat.empty": "Cuộc trò chuyện với Inventory Lens sẽ hiển thị ở đây.",
    "data.empty": (
        "Các nội dung đang chờ xác nhận, tình trạng của Workspace, các lần chạy phân nhóm "
        "và các so sánh giữa các lần chạy sẽ hiển thị ở đây."
    ),

    "workspace.heading": "Mở Workspace",
    "workspace.intro": (
        "Workspace là thư mục chứa mọi kết quả Inventory Lens tạo ra cho một tổ chức, "
        "thường là thư mục inventory-lens trong thư mục dự án của bạn."
    ),
    "workspace.folder": "Thư mục",
    "workspace.browse": "Chọn thư mục…",
    "workspace.look": "Tìm Workspace",
    "workspace.looking": "Đang tìm Workspace…",
    "workspace.found_one": "Tìm thấy 1 Workspace trong {folder}.",
    "workspace.found_many": "Tìm thấy {count} Workspace trong {folder}. Hãy chọn Workspace cần mở.",
    "workspace.found_none": (
        "Không tìm thấy Workspace nào trong {folder} hoặc các thư mục con của nó."
    ),
    "workspace.no_folder": "Không có thư mục nào tại {folder}.",
    "workspace.organization": "Tổ chức",
    "workspace.organization_unknown": "chưa ghi nhận",
    "workspace.last_activity": "Hoạt động gần nhất",
    "workspace.last_activity_none": "chưa có",
    "workspace.step_reached": "Bước đã đến",
    "workspace.open": "Mở",
    "workspace.not_a_workspace": "Không có Workspace nào tại {path}.",
    "workspace.current": "Workspace",
    "workspace.change": "Đổi Workspace",

    "create.heading": "Workspace mới",
    "create.intro": (
        "Chỉ tạo Workspace cho tổ chức chưa có. Inventory Lens không bao giờ tự tạo "
        "Workspace, trừ khi bạn yêu cầu tại đây."
    ),
    "create.existing": (
        "Thư mục này đã có Workspace. Để làm tiếp với một Workspace trong số đó, hãy mở nó "
        "ở phía trên. Chỉ tạo Workspace mới cho một tổ chức khác, trong một thư mục nằm "
        "cạnh chúng."
    ),
    "create.folder": "Thư mục của Workspace mới",
    "create.organization": "Tổ chức sử dụng Workspace này",
    "create.organization_missing": "Hãy cho biết tổ chức sử dụng Workspace này.",
    "create.folder_missing": "Hãy cho biết thư mục của Workspace mới.",
    "create.button": "Tạo Workspace",
    "create.nested": (
        "Không thể tạo Workspace tại đó, vì nó sẽ nằm bên trong hoặc bao quanh Workspace "
        "hiện có tại {path}. Hãy mở Workspace đó, hoặc chọn một thư mục nằm cạnh nó."
    ),
    "create.already_exists": "Đã có sẵn Workspace tại {path}. Workspace đó đã được mở.",

    "shortcut.offer": "Thêm Inventory Lens vào menu Start để mở ứng dụng từ đó?",
    "shortcut.add": "Thêm vào menu Start",
    "shortcut.decline": "Để sau",
    "shortcut.created": "Đã thêm Inventory Lens vào menu Start.",
    "shortcut.failed": "Không thể tạo lối tắt trong menu Start: {reason}",

    "error.generic": "Đã xảy ra lỗi: {reason}",
    "footer.version": "Phiên bản {version}",
}

TABLES: dict[str, dict[str, str]] = {"en": ENGLISH, "vi": VIETNAMESE}


def language(code: str | None) -> str:
    """`code` if the app has that language, else the default."""
    return code if code in TABLES else DEFAULT_LANGUAGE
