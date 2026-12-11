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
    "keys.open": "API keys",
    "keys.heading": "API keys",
    "keys.intro": (
        "Inventory Lens calls the LLM vendor you choose with your own API key. Your keys are "
        "kept only on this computer, in one file encrypted with a password you choose, never "
        "in a Workspace. The password is asked once each time you open Inventory Lens and is "
        "never saved."
    ),
    "keys.back": "Back",
    "keys.create_heading": "Choose a password for your keys",
    "keys.password": "Password",
    "keys.repeat": "Repeat the password",
    "keys.create_hint": (
        "At least {minimum} characters. If you forget it, the saved keys cannot be recovered: "
        "you would remove them and enter them again."
    ),
    "keys.create": "Protect my keys with this password",
    "keys.unlock_heading": "Enter your password to use your keys",
    "keys.unlock": "Unlock",
    "keys.forgot": "Forgot the password?",
    "keys.forgot_warning": (
        "The saved keys cannot be recovered without the password. You can remove them all "
        "and enter them again with a new password."
    ),
    "keys.forget": "Remove all saved keys",
    "keys.forgotten": "All saved keys were removed. Choose a new password to save keys again.",
    "keys.unlocked": "Your keys are unlocked until you close Inventory Lens.",
    "keys.lock": "Lock the keys now",
    "keys.set": "Key set",
    "keys.not_set": "No key",
    "keys.placeholder": "Paste the API key",
    "keys.save": "Save key",
    "keys.replace": "Replace key",
    "keys.remove": "Remove key",
    "keys.saved": "The key for {provider} is saved.",
    "keys.removed": "The key for {provider} is removed.",
    "keys.wrong_password": "That password does not open your keys.",
    "keys.password_short": "The password must be at least {minimum} characters long.",
    "keys.password_mismatch": "The two passwords are not the same.",
    "keys.key_empty": "Paste the API key first.",
    "keys.locked": "Your keys are locked. Enter your password first.",
    "keys.failed": "The key file could not be used: {reason}",

    "llm.heading": "LLM for this Workspace",
    "llm.intro": (
        "Choose the vendor and model the chat uses for this Workspace. Everything Inventory "
        "Lens sends from this Workspace goes to that vendor alone. Changing the vendor asks "
        "you to agree to the notice again."
    ),
    "llm.provider": "Vendor",
    "llm.model": "Model",
    "llm.experimental": "{label} (experimental)",
    "llm.experimental_note": (
        "Models marked experimental have not yet passed Inventory Lens's full evaluation. "
        "Check their results with extra care."
    ),
    "llm.save": "Use this vendor and model",
    "llm.none": "No vendor is chosen for this Workspace yet.",
    "llm.saved": "This Workspace now uses {model} from {vendor}.",
    "llm.vendor_changed": (
        "This Workspace now uses {model} from {vendor}. Agree to the notice naming {vendor} "
        "before anything is sent to it."
    ),

    "setup.heading": "Before the chat",
    "setup.key_set": "The API key for {provider} is set.",
    "setup.key_missing": "No API key is set for {provider}.",
    "setup.keys_locked": "Your API keys are locked.",
    "setup.manage_keys": "API keys…",
    "setup.notice_done": "You agreed to the notice naming {vendor}.",
    "setup.notice_needed": (
        "Before anything from this Workspace is sent to {vendor}, read the notice and agree "
        "to it."
    ),
    "setup.notice_show": "Read the notice",
    "setup.notice_declined": (
        "The notice was not agreed to, so nothing from this Workspace is sent to {vendor}."
    ),
    "setup.ready": "Ready: the chat will use {model} from {vendor}.",

    "dialog.heading": "Inventory Lens asks you to confirm",
    "dialog.note": (
        "This text is written by Inventory Lens itself, not by an LLM, and your answer goes "
        "straight to Inventory Lens."
    ),
    "dialog.accept": "Accept",
    "dialog.decline": "Decline",
    "dialog.close": "Close without answering",
    "dialog.gone": "That dialog is no longer open.",
    "error.engine": "Inventory Lens refused: {reason}",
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
    "keys.open": "Khóa API",
    "keys.heading": "Khóa API",
    "keys.intro": (
        "Inventory Lens gọi nhà cung cấp LLM bạn chọn bằng khóa API của chính bạn. Các khóa "
        "chỉ được lưu trên máy tính này, trong một tệp được mã hóa bằng mật khẩu do bạn đặt, "
        "không bao giờ lưu trong Workspace. Mật khẩu được hỏi một lần mỗi khi bạn mở "
        "Inventory Lens và không bao giờ được lưu lại."
    ),
    "keys.back": "Quay lại",
    "keys.create_heading": "Đặt mật khẩu cho các khóa",
    "keys.password": "Mật khẩu",
    "keys.repeat": "Nhập lại mật khẩu",
    "keys.create_hint": (
        "Tối thiểu {minimum} ký tự. Nếu quên mật khẩu, không thể khôi phục các khóa đã lưu: "
        "bạn sẽ phải xóa chúng và nhập lại."
    ),
    "keys.create": "Bảo vệ các khóa bằng mật khẩu này",
    "keys.unlock_heading": "Nhập mật khẩu để dùng các khóa",
    "keys.unlock": "Mở khóa",
    "keys.forgot": "Quên mật khẩu?",
    "keys.forgot_warning": (
        "Không thể khôi phục các khóa đã lưu nếu không có mật khẩu. Bạn có thể xóa tất cả "
        "và nhập lại với mật khẩu mới."
    ),
    "keys.forget": "Xóa tất cả khóa đã lưu",
    "keys.forgotten": "Đã xóa tất cả khóa đã lưu. Hãy đặt mật khẩu mới để lưu lại khóa.",
    "keys.unlocked": "Các khóa được mở cho đến khi bạn đóng Inventory Lens.",
    "keys.lock": "Khóa lại ngay",
    "keys.set": "Đã có khóa",
    "keys.not_set": "Chưa có khóa",
    "keys.placeholder": "Dán khóa API",
    "keys.save": "Lưu khóa",
    "keys.replace": "Thay khóa",
    "keys.remove": "Xóa khóa",
    "keys.saved": "Đã lưu khóa cho {provider}.",
    "keys.removed": "Đã xóa khóa của {provider}.",
    "keys.wrong_password": "Mật khẩu này không mở được các khóa của bạn.",
    "keys.password_short": "Mật khẩu phải có ít nhất {minimum} ký tự.",
    "keys.password_mismatch": "Hai mật khẩu không giống nhau.",
    "keys.key_empty": "Hãy dán khóa API trước.",
    "keys.locked": "Các khóa đang bị khóa. Hãy nhập mật khẩu trước.",
    "keys.failed": "Không dùng được tệp khóa: {reason}",

    "llm.heading": "LLM cho Workspace này",
    "llm.intro": (
        "Chọn nhà cung cấp và mô hình mà cuộc trò chuyện dùng cho Workspace này. Mọi nội dung "
        "Inventory Lens gửi đi từ Workspace này chỉ đến nhà cung cấp đó. Khi đổi nhà cung "
        "cấp, bạn sẽ được hỏi lại để đồng ý với thông báo."
    ),
    "llm.provider": "Nhà cung cấp",
    "llm.model": "Mô hình",
    "llm.experimental": "{label} (thử nghiệm)",
    "llm.experimental_note": (
        "Các mô hình được đánh dấu thử nghiệm chưa vượt qua bài đánh giá đầy đủ của "
        "Inventory Lens. Hãy kiểm tra kết quả của chúng thật cẩn thận."
    ),
    "llm.save": "Dùng nhà cung cấp và mô hình này",
    "llm.none": "Workspace này chưa chọn nhà cung cấp.",
    "llm.saved": "Workspace này giờ dùng {model} của {vendor}.",
    "llm.vendor_changed": (
        "Workspace này giờ dùng {model} của {vendor}. Hãy đồng ý với thông báo nêu tên "
        "{vendor} trước khi có bất kỳ nội dung nào được gửi đến đó."
    ),

    "setup.heading": "Trước khi trò chuyện",
    "setup.key_set": "Đã có khóa API cho {provider}.",
    "setup.key_missing": "Chưa có khóa API cho {provider}.",
    "setup.keys_locked": "Các khóa API đang bị khóa.",
    "setup.manage_keys": "Khóa API…",
    "setup.notice_done": "Bạn đã đồng ý với thông báo nêu tên {vendor}.",
    "setup.notice_needed": (
        "Trước khi bất kỳ nội dung nào từ Workspace này được gửi đến {vendor}, hãy đọc thông "
        "báo và đồng ý."
    ),
    "setup.notice_show": "Đọc thông báo",
    "setup.notice_declined": (
        "Bạn chưa đồng ý với thông báo, nên không có nội dung nào từ Workspace này được gửi "
        "đến {vendor}."
    ),
    "setup.ready": "Đã sẵn sàng: cuộc trò chuyện sẽ dùng {model} của {vendor}.",

    "dialog.heading": "Inventory Lens đề nghị bạn xác nhận",
    "dialog.note": (
        "Nội dung này do chính Inventory Lens viết, không phải do LLM, và câu trả lời của bạn "
        "được gửi thẳng đến Inventory Lens."
    ),
    "dialog.accept": "Chấp nhận",
    "dialog.decline": "Từ chối",
    "dialog.close": "Đóng mà không trả lời",
    "dialog.gone": "Hộp thoại đó không còn mở.",
    "error.engine": "Inventory Lens từ chối: {reason}",
}

TABLES: dict[str, dict[str, str]] = {"en": ENGLISH, "vi": VIETNAMESE}


def language(code: str | None) -> str:
    """`code` if the app has that language, else the default."""
    return code if code in TABLES else DEFAULT_LANGUAGE
