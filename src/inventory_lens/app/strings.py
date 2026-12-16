"""The text of the app's own screens, in English and Vietnamese, all of it in this file for
review. Each key in VIETNAMESE translates the same key in ENGLISH. Workspace names, folder
paths are shown as they are, and so is what the engine reports in its own words, except a
Workspace's step reached, which the app translates from the engine's step codes (#101).
Analyst, Workspace, Field Mapping, Look-back Window, Lifecycle Class, Data Source, Data
Landscape, New and Obsolete stay in English in Vietnamese text, as in the workbooks' Glossary
Sheet. Plurals stay as they are ("các Data Source"), and the Data Landscape Summary keeps its
whole English name.

`{name}` marks a value the page fills in, and must appear in both languages."""

from __future__ import annotations

from inventory_lens.output_text import english as output_english
from inventory_lens.output_text import vietnamese as output_vietnamese

LANGUAGES = ("en", "vi")
DEFAULT_LANGUAGE = "en"

# Terms that stay in English in the Vietnamese text (CONTEXT.md, the issue's decisions).
KEPT_IN_ENGLISH = (
    "Analyst", "Workspace", "Field Mapping", "Look-back Window", "Lifecycle Class", "New",
    "Obsolete", "Data Source", "Data Landscape",
)

ENGLISH: dict[str, str] = {
    "app.title": "Inventory Lens",
    "language.label": "Language",
    "language.en": "English",
    "language.vi": "Tiếng Việt",

    "tab.chat": "Chat",
    "tab.data": "Data",
    "chat.empty": "The chat with Inventory Lens will appear here.",
    "chat.using": "Chat with {model} from {vendor}.",
    "chat.settings": "LLM settings…",
    "chat.new": "New conversation",
    "chat.start": (
        "Write your first message to start. Inventory Lens opens this Workspace and carries "
        "on from where it is."
    ),
    "chat.resumed": "Conversation started {started}, kept in this Workspace.",
    "chat.placeholder": "Write to Inventory Lens…",
    "chat.send": "Send",
    "chat.stop": "Stop",
    "chat.working": "Inventory Lens is working…",
    "chat.dialog_waiting": (
        "A dialog is waiting for your answer below. Only you can answer it: the LLM cannot "
        "see it or press it."
    ),
    "chat.dialog_refused": (
        "Inventory Lens asked for a dialog this app cannot show, so nothing was confirmed: "
        "{reason}"
    ),
    "chat.retry": "{vendor} is busy. Trying again in {seconds} seconds…",
    "chat.stopped": "Stopped.",
    "chat.limit": (
        "Inventory Lens made {calls} calls for this message and stopped there. Send a message "
        "to carry on."
    ),
    "chat.cost": "Estimated cost of this conversation: US${usd} ({calls} calls to {vendor}).",
    "chat.cost_note": (
        "Estimated from {vendor}'s list prices; your bill may differ. There is no spending "
        "limit."
    ),
    "chat.cost_unpriced": "{count} calls have no known price and are not counted.",
    "chat.tool.running": "Running {name}",
    "chat.tool.done": "Ran {name}",
    "chat.tool.error": "{name} was refused",
    "chat.tool.not_run": "{name} was not run",
    "chat.error.key": "{vendor} refused the API key. Check it under API keys. ({reason})",
    "chat.error.quota": "{vendor} says a quota for this key is used up: {reason}",
    "chat.error.busy": (
        "{vendor} is still busy after several tries. Send your message again in a moment. "
        "({reason})"
    ),
    "chat.error.connection": (
        "Could not reach {vendor}. Check your internet connection and send your message "
        "again. ({reason})"
    ),
    "chat.error.refused": "{vendor} refused the request: {reason}",
    "chat.error.engine": (
        "Inventory Lens stopped in the middle of its work: {reason}. Send your message again "
        "to restart it."
    ),
    "chat.error.failed": "Something went wrong: {reason}",
    "chat.error.chat_busy": "Inventory Lens is still answering. Wait, or stop it first.",
    "chat.error.not_ready": "Finish the steps above before chatting.",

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
    "workspace.launch_refused": (
        "Inventory Lens was asked to open {path}, but there is no Workspace in that "
        "folder, so nothing was opened. Choose a Workspace below."
    ),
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
    "dialog.cancel": "Cancel",
    "dialog.asked_chat": "Asked in the chat.",
    "dialog.asked_page": "Asked when you set up the LLM.",
    "dialog.asked_weekly": "Asked when you set or removed the Weekly Check on the Data tab.",
    "dialog.gone": "That dialog is no longer open.",
    "error.engine": "Inventory Lens refused: {reason}",

    # The Data tab: what the engine returns for the open Workspace, read without changing
    # anything. Codes the engine returns are translated here; its own sentences, class names
    # and setting names are shown as returned.
    "data.intro": (
        "What Inventory Lens has recorded in this Workspace, read without changing anything. "
        "Numbers and dates are shown exactly as Inventory Lens works them out."
    ),
    "data.refresh": "Refresh",
    "data.loading": "Reading the Workspace…",
    "data.yes": "Yes",
    "data.no": "No",
    "data.none": "None",
    "data.show": "Show",
    "data.previous": "Previous page",
    "data.next": "Next page",

    "data.pending.heading": "Pending Confirmations",
    "data.pending.intro": (
        "What Inventory Lens is waiting for you to confirm now. Answering a card here also "
        "closes it in the chat."
    ),
    "data.pending.empty": "Nothing is waiting for your Confirmation.",

    "data.status.heading": "Workspace status",
    "data.status.notice": "Notice about what is sent to the LLM acknowledged",
    "data.status.output_language": "Output Language",
    "data.status.landscape_confirmed": "Data Landscape confirmed",
    "data.status.discovery_complete": "Discovery complete",
    "data.status.plan": "Segmentation Plan",
    "data.output_language.english": "English",
    "data.output_language.vietnamese": "Vietnamese",
    "data.output_language.none": "not chosen yet",
    "data.plan.none": "not drafted yet",
    "data.plan.draft": "draft",
    "data.plan.confirmed": "confirmed",
    "data.plan.unreadable": "cannot be read",
    "data.plan.invalid": "not valid",
    "data.plan.stale": (
        "It is a Stale Plan: {data_sources} changed since it was drafted. A new plan must be "
        "drafted from a fresh round of Profiling before the next Segmentation Run."
    ),
    "data.plan.edited": (
        "It was edited since it was confirmed, so it must be confirmed again before any "
        "Segmentation Run."
    ),
    "data.plan.not_recorded": (
        "No Confirmation of it is recorded, so it must be confirmed again before any "
        "Segmentation Run."
    ),
    "data.plan.problem": "The plan file cannot be used: {problem}",

    "data.update.heading": "Data Update in progress",
    "data.update.replaced": "{data_source}: {replaced} replaced by {by}, confirmed {confirmed_at}",
    "data.update.appended": "{data_source}: {by} appended to {appended_to}, confirmed {confirmed_at}",
    "data.update.steps": "Steps to do again",
    "data.update.done": "done",
    "data.update.not_done": "not done yet",

    "data.waiting.heading": "New files waiting for Confirmation",
    "data.waiting.none": "No new file is waiting for Confirmation.",
    "data.measured_by.weekly_check": "the Weekly Check",
    "data.measured_by.measure_data_update": "on request in the chat",

    "data.exports.heading": "New exports not yet confirmed",
    "data.exports.more_than_one": (
        "Several new exports for {data_source} are not yet part of the data. Only the newest "
        "waits for Confirmation, so confirming it alone could leave the older exports' days "
        "out: take them oldest first."
    ),

    "data.weekly.heading": "Weekly Check",
    "data.weekly.none": "No Weekly Check is set.",
    "data.weekly.export_folder": "Export Folder",
    "data.weekly.schedule": "Runs",
    "data.weekly.when": "{day} at {time}",
    "data.weekly.last_check": "Last check",
    "data.weekly.never": "not run yet",
    "data.weekly.outcome": "Outcome",
    "data.weekly.outcome.measured": "new files were measured",
    "data.weekly.outcome.nothing_measured": "new files were found, but none could be measured",
    "data.weekly.outcome.nothing_new": "nothing new",
    "data.weekly.outcome.skipped": "skipped: {reason}",
    "data.weekly.version_differs": (
        "The Weekly Check runs engine {recorded_version}, and this is {running_version}. "
        "Setting the Weekly Check again, with your Confirmation, makes it run this one."
    ),
    "data.weekly.intro": (
        "Once a week, on Windows, the Weekly Check looks in the Export Folder for your "
        "newer exports and measures them; nothing changes until you confirm. When it "
        "finds something it notifies you, and if this app's Start-menu shortcut is there, "
        "clicking the notification opens this Workspace here."
    ),
    "data.weekly.day": "Day",
    "data.weekly.time": "Time",
    "data.weekly.set": "Set the Weekly Check…",
    "data.weekly.change": "Change the Weekly Check…",
    "data.weekly.remove": "Remove the Weekly Check…",
    "data.weekly.set_note": (
        "Inventory Lens then shows you in a dialog below exactly what it will set or "
        "remove; only your Confirmation there changes anything."
    ),
    "data.weekly.windows_only": "The Weekly Check can only be set on Windows.",
    "data.weekly.answer_card": (
        "Inventory Lens is waiting for your answer in the dialog below."
    ),
    "data.weekly.saved": "The Weekly Check is set.",
    "data.weekly.removed": "The Weekly Check is removed.",
    "data.weekly.declined": "Nothing changed: the Weekly Check was not confirmed.",
    "data.weekly.busy": "Answer the dialog that is already open first.",
    "data.weekly.folder_missing": "Give the Export Folder first.",
    "data.weekly.task_found": "Scheduled task on this computer",
    "data.weekly.task_missing": (
        "The Weekly Check's scheduled task is not on this computer. Setting the Weekly "
        "Check again, with your Confirmation, creates it."
    ),
    "data.weekly.history": "Weekly Checks so far",
    "data.weekly.column.checked_at": "Checked at",
    "data.weekly.column.files": "Files",
    "data.weekly.column.notification": "Notification",
    "data.day.monday": "Monday",
    "data.day.tuesday": "Tuesday",
    "data.day.wednesday": "Wednesday",
    "data.day.thursday": "Thursday",
    "data.day.friday": "Friday",
    "data.day.saturday": "Saturday",
    "data.day.sunday": "Sunday",

    "data.landscape.heading": "Data Landscape Summary",
    "data.landscape.measuring": "Measuring the Data Landscape…",
    "data.landscape.not_yet": (
        "There is no Data Landscape Summary yet: the Field Mapping is not confirmed."
    ),
    "data.landscape.unavailable": "The Data Landscape cannot be measured now: {reason}",
    "data.landscape.parts": "Parts of the Canonical Model",
    "data.landscape.measures": "Measures",
    "data.landscape.discrepancies": "Discrepancies",
    "data.part.item_master": "Item Master",
    "data.part.movements": "Movements",
    "data.part.stock_snapshots": "Stock Snapshots",
    "data.part.locations": "Locations",
    "data.measure.movements": "Movements",
    "data.measure.pick_movements": "Pick Movements",
    "data.measure.earliest_date": "Earliest date",
    "data.measure.latest_date": "Latest date",
    "data.measure.history_days": "Days of history",
    "data.measure.clients": "Clients",
    "data.measure.items": "Items",
    "data.measure.unmapped_movements": "Movements without a Movement Type",
    "data.measure.unreadable_picks": "Unreadable picks",
    "data.measure.returns": "Returns",
    "data.measure.negative_quantities": "Negative quantities",
    "data.measure.outliers": "Outliers",
    "data.measure.internal_moves": "Internal moves",
    "data.measure.adjustments": "Adjustments",
    "data.measure.new_items": "New Items",
    "data.measure.obsolete_items": "Obsolete Items",
    "data.measure.picks_with_order_reference": "Picks with an order reference (%)",
    "data.measure.items_with_dimensions": "Items with dimensions (%)",
    "data.measure.items_with_unit_price": "Items with a unit price (%)",
    "data.discrepancy.open": "open",
    "data.discrepancy.resolved": "resolved",

    "data.column.data_source": "Data Source",
    "data.column.file": "File",
    "data.column.measured_by": "Measured by",
    "data.column.measured_at": "Measured at",
    "data.column.first_date": "First date",
    "data.column.last_date": "Last date",
    "data.column.waiting": "Waiting for Confirmation",
    "data.column.part": "Part",
    "data.column.rows": "Rows",
    "data.column.rows_left_out": "Rows left out",
    "data.column.fields": "Fields",
    "data.column.measure": "Measure",
    "data.column.value": "Value",
    "data.column.description": "What it measures",
    "data.column.statement": "Stated",
    "data.column.measured": "Measured",
    "data.column.status": "Status",
    "data.column.run": "Run",
    "data.column.ran_at": "Ran at",
    "data.column.segmentation_level": "Segmentation Level",
    "data.column.defaults_version": "Defaults version",
    "data.column.area": "Area",
    "data.column.method": "Method",
    "data.column.setting": "Setting",
    "data.column.earlier": "Earlier",
    "data.column.later": "Later",
    "data.column.change": "Change",

    "data.runs.heading": "Segmentation Runs",
    "data.runs.none": "No Segmentation Run is kept yet.",
    "data.level.items_warehouse_wide": "Items warehouse-wide",
    "data.level.items_within_each_client": "Items within each Client",
    "data.level.stocking_points": "Stocking Points",
    "data.run.heading": "Segmentation Run {run}",
    "data.run.loading": "Reading the Segmentation Run…",
    "data.run.class_summary": "Class Summary",
    "data.run.plan": "Segmentation Plan it used",
    "data.key.verdict": "Feasibility Verdict",
    "data.key.segmentation_level": "Segmentation Level",
    "data.key.look_back_window": "Look-back Window",
    "data.key.basis": "ABC Basis",
    "data.key.items": "Items",
    "data.key.stocking_points": "Stocking Points",
    "data.key.class": "Class",
    "data.key.item_share": "Share of Items",
    "data.key.kept_out": "Kept out by Lifecycle Class",
    "data.key.methods": "Methods",
    "data.key.choices": "Choices",
    "data.key.data_treatments": "Data Treatments",
    "data.key.lifecycle_classes": "Lifecycle Classes",
    "data.key.included": "Included",
    "data.key.parameters": "Parameters",
    "data.key.left_out_by": "Left out by",
    "data.key.overrides": "Overrides",
    "data.key.classes": "Classes",
    "data.key.grid": "Grid",
    "data.key.by_client": "By Client",
    "data.key.total_units_picked": "Total units picked",
    "data.key.units_share": "Share of units picked",
    "data.key.demand_periods": "Demand Periods",
    "data.key.items_without_demand": "Items without demand",
    "data.key.weeks": "Weeks",
    "data.key.price_field": "Price field",
    "data.key.items_without_unit_price": "Items without a unit price",
    "data.key.share_of_client_items": "Share of the Client's Items",
    "data.key.client_share_of_class": "Client's share of the class",
    "data.key.period": "Period",
    "data.key.count": "Count",
    "data.key.start": "From",
    "data.key.end": "To",

    "data.items.heading": "Look up Items",
    "data.items.heading_stocking_points": "Look up Stocking Points",
    "data.items.client": "Client",
    "data.items.item_code": "Item code",
    "data.items.site": "Site",
    "data.items.lifecycle_class": "Lifecycle Class",
    "data.items.any": "any",
    "data.items.look_up": "Look up",
    "data.items.clear": "Clear filters",
    "data.items.found": "{total} found. Page {page} of {pages}.",

    "data.comparison.heading": "Run Comparison",
    "data.comparison.need_two": "A Run Comparison needs at least two Segmentation Runs.",
    "data.comparison.earlier": "Earlier run",
    "data.comparison.later": "Later run",
    "data.comparison.compare": "Compare",
    "data.comparison.loading": "Comparing…",
    "data.comparison.title": (
        "Run {earlier} ({earlier_ran_at}) against run {later} ({later_ran_at})"
    ),
    "data.comparison.not_comparable": "These runs cannot be compared: {reason}",
    "data.comparison.reading.identical": (
        "Neither the plan nor the Data Sources differ between the two runs."
    ),
    "data.comparison.reading.plan_only": (
        "Only the plan differs: every Class Change below comes from the plan changes, not "
        "from the data."
    ),
    "data.comparison.reading.data_only": "Only the Data Sources differ: the plan is the same.",
    "data.comparison.reading.plan_and_data": (
        "Both the plan and the Data Sources differ: Inventory Lens cannot tell how much of a "
        "Class Change each caused."
    ),
    "data.comparison.plan_changes": "Plan changes",
    "data.comparison.data_changes": "Data Sources that differ",
    "data.comparison.in_both": "In both runs",
    "data.comparison.new_in_later": "New in the later run",
    "data.comparison.gone_from_earlier": "Gone from the later run",
    "data.comparison.only_in_earlier": "Applied only in the earlier run",
    "data.comparison.only_in_later": "Applied only in the later run",
    "data.comparison.compared": "Compared",
    "data.comparison.changed": "Changed",
    "data.comparison.unchanged": "Unchanged",
    "data.comparison.from_to": "From the earlier run (rows) to the later run (columns)",
    "data.comparison.cell_hint": "Choose a number to list those Items.",
    "data.comparison.show_changed": "List the Items that changed",
    "data.comparison.items_heading": "Item list",
    "data.change.changed": "changed",
    "data.change.new": "new in the later run",
    "data.change.gone": "gone from the later run",

    # A Workspace's step reached, by the code the engine reports (#101). The engine's own
    # English sentence is shown for a code the app does not know.
    "step.unreadable": "Unreadable: {problem}",
    "step.data_update_confirmed": "Data Update of {data_sources} confirmed",
    "step.to_do_again.profile_data_source": "Profiling to do again",
    "step.to_do_again.confirm_field_mapping": "Field Mapping to confirm again",
    "step.to_do_again.confirm_ved_classes": "VED classes of new Items to confirm",
    "step.to_do_again.confirm_data_landscape": "Data Landscape to confirm again",
    "step.to_do_again.complete_discovery": "Discovery to complete again",
    "step.to_do_again.draft_segmentation_plan": "Segmentation Plan to draft again",
    "step.to_do_again.confirm_segmentation_plan": "Segmentation Plan to confirm again",
    "step.notice_not_acknowledged": "Workspace created, notice not yet acknowledged",
    "step.no_data_source": "Notice acknowledged, no Data Source registered yet",
    "step.field_mapping_not_confirmed": (
        "{count} Data Sources registered, Field Mapping not yet confirmed"
    ),
    "step.field_mapping_not_confirmed.one": (
        "1 Data Source registered, Field Mapping not yet confirmed"
    ),
    "step.data_landscape_not_confirmed": (
        "Field Mapping confirmed, Data Landscape not yet confirmed"
    ),
    "step.discovery_not_complete": "Data Landscape confirmed, Discovery not yet complete",
    "step.discovery_complete": "Discovery complete",
    "step.segmentation_plan.draft": "Segmentation Plan drafted",
    "step.segmentation_plan.confirmed": "Segmentation Plan confirmed",
    "step.segmentation_plan.other": "Segmentation Plan {status}",
    "step.stale_plan": "a Stale Plan",
    "step.segmentation_runs": "{count} Segmentation Runs",
    "step.segmentation_runs.one": "1 Segmentation Run",
    "step.waiting.weekly_check": "{files} measured by the Weekly Check, waiting for Confirmation",
    "step.waiting.measure_data_update": "{files} measured, waiting for Confirmation",
    "step.exports_not_confirmed": "{count} new exports for {data_source} not yet confirmed",
    "step.engine_version_differs": (
        "the Weekly Check runs engine {recorded_version}, this is {running_version}"
    ),
}

VIETNAMESE: dict[str, str] = {
    "app.title": "Inventory Lens",
    "language.label": "Ngôn ngữ",
    "language.en": "English",
    "language.vi": "Tiếng Việt",

    "tab.chat": "Trò chuyện",
    "tab.data": "Dữ liệu",
    "chat.empty": "Cuộc trò chuyện với Inventory Lens sẽ hiển thị ở đây.",
    "chat.using": "Trò chuyện với {model} của {vendor}.",
    "chat.settings": "Cài đặt LLM…",
    "chat.new": "Cuộc trò chuyện mới",
    "chat.start": (
        "Hãy viết tin nhắn đầu tiên để bắt đầu. Inventory Lens sẽ mở Workspace này và tiếp "
        "tục từ chỗ đang dừng."
    ),
    "chat.resumed": "Cuộc trò chuyện bắt đầu lúc {started}, được lưu trong Workspace này.",
    "chat.placeholder": "Nhắn cho Inventory Lens…",
    "chat.send": "Gửi",
    "chat.stop": "Dừng",
    "chat.working": "Inventory Lens đang làm việc…",
    "chat.dialog_waiting": (
        "Một hộp thoại đang chờ bạn trả lời ở bên dưới. Chỉ bạn mới trả lời được: LLM không "
        "thấy và không thể bấm vào hộp thoại này."
    ),
    "chat.dialog_refused": (
        "Inventory Lens yêu cầu một hộp thoại mà ứng dụng không hiển thị được, nên không có "
        "gì được xác nhận: {reason}"
    ),
    "chat.retry": "{vendor} đang bận. Sẽ thử lại sau {seconds} giây…",
    "chat.stopped": "Đã dừng.",
    "chat.limit": (
        "Inventory Lens đã thực hiện {calls} lượt gọi cho tin nhắn này và dừng ở đó. Hãy gửi "
        "tin nhắn để tiếp tục."
    ),
    "chat.cost": (
        "Chi phí ước tính của cuộc trò chuyện này: {usd} USD ({calls} lượt gọi đến {vendor})."
    ),
    "chat.cost_note": (
        "Ước tính theo bảng giá niêm yết của {vendor}; hóa đơn thực tế có thể khác. Không có "
        "giới hạn chi tiêu."
    ),
    "chat.cost_unpriced": "{count} lượt gọi chưa có giá nên không được tính.",
    "chat.tool.running": "Đang chạy {name}",
    "chat.tool.done": "Đã chạy {name}",
    "chat.tool.error": "{name} bị từ chối",
    "chat.tool.not_run": "{name} không được chạy",
    "chat.error.key": (
        "{vendor} từ chối khóa API. Hãy kiểm tra trong mục Khóa API. ({reason})"
    ),
    "chat.error.quota": "{vendor} cho biết hạn mức của khóa này đã dùng hết: {reason}",
    "chat.error.busy": (
        "{vendor} vẫn bận sau nhiều lần thử. Hãy gửi lại tin nhắn sau ít phút. ({reason})"
    ),
    "chat.error.connection": (
        "Không kết nối được với {vendor}. Hãy kiểm tra kết nối internet và gửi lại tin nhắn. "
        "({reason})"
    ),
    "chat.error.refused": "{vendor} từ chối yêu cầu: {reason}",
    "chat.error.engine": (
        "Inventory Lens đã dừng giữa chừng: {reason}. Hãy gửi lại tin nhắn để khởi động lại."
    ),
    "chat.error.failed": "Đã có lỗi: {reason}",
    "chat.error.chat_busy": "Inventory Lens vẫn đang trả lời. Hãy chờ, hoặc dừng trước.",
    "chat.error.not_ready": "Hãy hoàn tất các bước ở trên trước khi trò chuyện.",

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
    "workspace.launch_refused": (
        "Inventory Lens được yêu cầu mở {path}, nhưng thư mục đó không có Workspace nào, "
        "nên không mở gì cả. Hãy chọn một Workspace bên dưới."
    ),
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
    "dialog.cancel": "Hủy",
    "dialog.asked_chat": "Được hỏi trong cuộc trò chuyện.",
    "dialog.asked_page": "Được hỏi khi bạn thiết lập LLM.",
    "dialog.asked_weekly": (
        "Được hỏi khi bạn thiết lập hoặc gỡ bỏ kiểm tra hằng tuần ở thẻ Dữ liệu."
    ),
    "dialog.gone": "Hộp thoại đó không còn mở.",
    "error.engine": "Inventory Lens từ chối: {reason}",

    "data.intro": (
        "Những gì Inventory Lens đã ghi nhận trong Workspace này, được đọc mà không thay đổi "
        "gì. Các con số và ngày tháng được hiển thị đúng như Inventory Lens tính ra."
    ),
    "data.refresh": "Làm mới",
    "data.loading": "Đang đọc Workspace…",
    "data.yes": "Có",
    "data.no": "Không",
    "data.none": "Không có",
    "data.show": "Xem",
    "data.previous": "Trang trước",
    "data.next": "Trang sau",

    "data.pending.heading": "Nội dung đang chờ xác nhận",
    "data.pending.intro": (
        "Những gì Inventory Lens đang chờ bạn xác nhận lúc này. Trả lời một thẻ ở đây cũng "
        "đóng thẻ đó trong cuộc trò chuyện."
    ),
    "data.pending.empty": "Không có nội dung nào đang chờ bạn xác nhận.",

    "data.status.heading": "Tình trạng Workspace",
    "data.status.notice": "Đã đồng ý với thông báo về những gì được gửi cho LLM",
    "data.status.output_language": "Ngôn ngữ của tệp kết quả",
    "data.status.landscape_confirmed": "Data Landscape đã được xác nhận",
    "data.status.discovery_complete": "Đã hoàn tất giai đoạn tìm hiểu dữ liệu",
    "data.status.plan": "Kế hoạch phân nhóm",
    "data.output_language.english": "Tiếng Anh",
    "data.output_language.vietnamese": "Tiếng Việt",
    "data.output_language.none": "chưa chọn",
    "data.plan.none": "chưa soạn",
    "data.plan.draft": "bản nháp",
    "data.plan.confirmed": "đã xác nhận",
    "data.plan.unreadable": "không đọc được",
    "data.plan.invalid": "không hợp lệ",
    "data.plan.stale": (
        "Kế hoạch đã lỗi thời: {data_sources} đã thay đổi kể từ khi kế hoạch được soạn. Cần "
        "soạn kế hoạch mới từ một lần lập hồ sơ dữ liệu mới trước lần chạy phân nhóm tiếp theo."
    ),
    "data.plan.edited": (
        "Kế hoạch đã bị sửa sau khi được xác nhận, nên phải được xác nhận lại trước mọi lần "
        "chạy phân nhóm."
    ),
    "data.plan.not_recorded": (
        "Chưa có xác nhận nào được ghi nhận cho kế hoạch này, nên phải xác nhận lại trước "
        "mọi lần chạy phân nhóm."
    ),
    "data.plan.problem": "Không thể dùng tệp kế hoạch: {problem}",

    "data.update.heading": "Cập nhật dữ liệu đang thực hiện",
    "data.update.replaced": (
        "{data_source}: {replaced} được thay bằng {by}, xác nhận lúc {confirmed_at}"
    ),
    "data.update.appended": (
        "{data_source}: {by} được nối thêm vào {appended_to}, xác nhận lúc {confirmed_at}"
    ),
    "data.update.steps": "Các bước cần làm lại",
    "data.update.done": "đã xong",
    "data.update.not_done": "chưa xong",

    "data.waiting.heading": "Tệp mới đang chờ xác nhận",
    "data.waiting.none": "Không có tệp mới nào đang chờ xác nhận.",
    "data.measured_by.weekly_check": "lần kiểm tra hằng tuần",
    "data.measured_by.measure_data_update": "theo yêu cầu trong cuộc trò chuyện",

    "data.exports.heading": "Tệp xuất mới chưa được xác nhận",
    "data.exports.more_than_one": (
        "Có nhiều tệp xuất mới cho {data_source} chưa được đưa vào dữ liệu. Chỉ tệp mới nhất "
        "đang chờ xác nhận, nên nếu chỉ xác nhận tệp đó thì các ngày của những tệp cũ hơn có "
        "thể bị bỏ sót: hãy xử lý lần lượt từ tệp cũ nhất."
    ),

    "data.weekly.heading": "Kiểm tra hằng tuần",
    "data.weekly.none": "Chưa thiết lập kiểm tra hằng tuần.",
    "data.weekly.export_folder": "Thư mục nhận tệp xuất",
    "data.weekly.schedule": "Lịch chạy",
    "data.weekly.when": "{day} lúc {time}",
    "data.weekly.last_check": "Lần kiểm tra gần nhất",
    "data.weekly.never": "chưa chạy lần nào",
    "data.weekly.outcome": "Kết quả",
    "data.weekly.outcome.measured": "đã đo các tệp mới",
    "data.weekly.outcome.nothing_measured": "có tệp mới nhưng không đo được tệp nào",
    "data.weekly.outcome.nothing_new": "không có gì mới",
    "data.weekly.outcome.skipped": "đã bỏ qua: {reason}",
    "data.weekly.version_differs": (
        "Lần kiểm tra hằng tuần đang chạy phiên bản {recorded_version}, còn phiên bản hiện "
        "tại là {running_version}. Thiết lập lại kiểm tra hằng tuần, với xác nhận của bạn, "
        "sẽ cho nó chạy phiên bản này."
    ),
    "data.weekly.intro": (
        "Mỗi tuần một lần, trên Windows, kiểm tra hằng tuần tìm các tệp xuất mới hơn "
        "trong thư mục nhận tệp xuất và đo chúng; không có gì thay đổi cho đến khi bạn "
        "xác nhận. Khi tìm thấy tệp mới, nó sẽ thông báo cho bạn, và nếu có lối tắt của "
        "ứng dụng này trong menu Start, bấm vào thông báo sẽ mở Workspace này tại đây."
    ),
    "data.weekly.day": "Ngày",
    "data.weekly.time": "Giờ",
    "data.weekly.set": "Thiết lập kiểm tra hằng tuần…",
    "data.weekly.change": "Thay đổi kiểm tra hằng tuần…",
    "data.weekly.remove": "Gỡ bỏ kiểm tra hằng tuần…",
    "data.weekly.set_note": (
        "Sau đó Inventory Lens sẽ cho bạn thấy chính xác những gì sẽ được thiết lập hoặc "
        "gỡ bỏ trong một hộp thoại bên dưới; chỉ khi bạn xác nhận ở đó thì mới có thay "
        "đổi."
    ),
    "data.weekly.windows_only": "Chỉ có thể thiết lập kiểm tra hằng tuần trên Windows.",
    "data.weekly.answer_card": "Inventory Lens đang chờ bạn trả lời trong hộp thoại bên dưới.",
    "data.weekly.saved": "Đã thiết lập kiểm tra hằng tuần.",
    "data.weekly.removed": "Đã gỡ bỏ kiểm tra hằng tuần.",
    "data.weekly.declined": "Không có gì thay đổi: kiểm tra hằng tuần chưa được xác nhận.",
    "data.weekly.busy": "Hãy trả lời hộp thoại đang mở trước.",
    "data.weekly.folder_missing": "Hãy nhập thư mục nhận tệp xuất trước.",
    "data.weekly.task_found": "Tác vụ đã lên lịch trên máy này",
    "data.weekly.task_missing": (
        "Không tìm thấy tác vụ đã lên lịch của kiểm tra hằng tuần trên máy này. Thiết lập "
        "lại kiểm tra hằng tuần, với xác nhận của bạn, sẽ tạo lại tác vụ đó."
    ),
    "data.weekly.history": "Các lần kiểm tra hằng tuần",
    "data.weekly.column.checked_at": "Thời điểm kiểm tra",
    "data.weekly.column.files": "Tệp",
    "data.weekly.column.notification": "Thông báo",
    "data.day.monday": "Thứ Hai",
    "data.day.tuesday": "Thứ Ba",
    "data.day.wednesday": "Thứ Tư",
    "data.day.thursday": "Thứ Năm",
    "data.day.friday": "Thứ Sáu",
    "data.day.saturday": "Thứ Bảy",
    "data.day.sunday": "Chủ Nhật",

    "data.landscape.heading": "Data Landscape Summary",
    "data.landscape.measuring": "Đang đo Data Landscape…",
    "data.landscape.not_yet": (
        "Chưa có Data Landscape Summary: Field Mapping chưa được xác nhận."
    ),
    "data.landscape.unavailable": "Hiện không thể đo Data Landscape: {reason}",
    "data.landscape.parts": "Các phần của mô hình dữ liệu chuẩn",
    "data.landscape.measures": "Các chỉ số đo được",
    "data.landscape.discrepancies": "Điểm chênh lệch",
    "data.part.item_master": "Danh mục mặt hàng",
    "data.part.movements": "Phát sinh nhập xuất",
    "data.part.stock_snapshots": "Ảnh chụp tồn kho",
    "data.part.locations": "Vị trí lưu trữ",
    "data.measure.movements": "Số phát sinh",
    "data.measure.pick_movements": "Số phát sinh lấy hàng",
    "data.measure.earliest_date": "Ngày sớm nhất",
    "data.measure.latest_date": "Ngày muộn nhất",
    "data.measure.history_days": "Số ngày lịch sử",
    "data.measure.clients": "Số khách hàng",
    "data.measure.items": "Số mặt hàng",
    "data.measure.unmapped_movements": "Phát sinh chưa có loại phát sinh",
    "data.measure.unreadable_picks": "Lượt lấy hàng không đọc được",
    "data.measure.returns": "Hàng trả lại",
    "data.measure.negative_quantities": "Số lượng âm",
    "data.measure.outliers": "Giá trị bất thường",
    "data.measure.internal_moves": "Di chuyển nội bộ",
    "data.measure.adjustments": "Điều chỉnh",
    "data.measure.new_items": "Mặt hàng New",
    "data.measure.obsolete_items": "Mặt hàng Obsolete",
    "data.measure.picks_with_order_reference": "Lượt lấy hàng có số tham chiếu đơn hàng (%)",
    "data.measure.items_with_dimensions": "Mặt hàng có kích thước (%)",
    "data.measure.items_with_unit_price": "Mặt hàng có đơn giá (%)",
    "data.discrepancy.open": "chưa giải quyết",
    "data.discrepancy.resolved": "đã giải quyết",

    "data.column.data_source": "Data Source",
    "data.column.file": "Tệp",
    "data.column.measured_by": "Được đo bởi",
    "data.column.measured_at": "Thời điểm đo",
    "data.column.first_date": "Ngày đầu",
    "data.column.last_date": "Ngày cuối",
    "data.column.waiting": "Đang chờ xác nhận",
    "data.column.part": "Phần",
    "data.column.rows": "Số dòng",
    "data.column.rows_left_out": "Số dòng bị loại",
    "data.column.fields": "Trường dữ liệu",
    "data.column.measure": "Chỉ số",
    "data.column.value": "Giá trị",
    "data.column.description": "Ý nghĩa",
    "data.column.statement": "Đã nêu",
    "data.column.measured": "Đo được",
    "data.column.status": "Trạng thái",
    "data.column.run": "Lần chạy",
    "data.column.ran_at": "Thời điểm chạy",
    "data.column.segmentation_level": "Cấp phân nhóm",
    "data.column.defaults_version": "Phiên bản giá trị mặc định",
    "data.column.area": "Phạm vi",
    "data.column.method": "Phương pháp",
    "data.column.setting": "Thiết lập",
    "data.column.earlier": "Lần trước",
    "data.column.later": "Lần sau",
    "data.column.change": "Thay đổi",

    "data.runs.heading": "Các lần chạy phân nhóm",
    "data.runs.none": "Chưa có lần chạy phân nhóm nào được lưu.",
    "data.level.items_warehouse_wide": "Mặt hàng trên toàn kho",
    "data.level.items_within_each_client": "Mặt hàng trong từng khách hàng",
    "data.level.stocking_points": "Điểm tồn kho",
    "data.run.heading": "Lần chạy phân nhóm {run}",
    "data.run.loading": "Đang đọc lần chạy phân nhóm…",
    "data.run.class_summary": "Tóm tắt các nhóm",
    "data.run.plan": "Kế hoạch phân nhóm đã dùng",
    "data.key.verdict": "Đánh giá khả thi",
    "data.key.segmentation_level": "Cấp phân nhóm",
    "data.key.look_back_window": "Look-back Window",
    "data.key.basis": "Căn cứ ABC",
    "data.key.items": "Số mặt hàng",
    "data.key.stocking_points": "Số điểm tồn kho",
    "data.key.class": "Nhóm",
    "data.key.item_share": "Tỷ lệ mặt hàng",
    "data.key.kept_out": "Bị loại theo Lifecycle Class",
    "data.key.methods": "Phương pháp",
    "data.key.choices": "Lựa chọn",
    "data.key.data_treatments": "Cách xử lý dữ liệu",
    "data.key.lifecycle_classes": "Lifecycle Class",
    "data.key.included": "Được áp dụng",
    "data.key.parameters": "Tham số",
    "data.key.left_out_by": "Bị bỏ ra bởi",
    "data.key.overrides": "Quyết định áp dụng bất chấp đánh giá không khả thi",
    "data.key.classes": "Các nhóm",
    "data.key.grid": "Bảng kết hợp",
    "data.key.by_client": "Theo khách hàng",
    "data.key.total_units_picked": "Tổng số lượng đã lấy",
    "data.key.units_share": "Tỷ lệ số lượng đã lấy",
    "data.key.demand_periods": "Các kỳ nhu cầu",
    "data.key.items_without_demand": "Mặt hàng không có nhu cầu",
    "data.key.weeks": "Các tuần",
    "data.key.price_field": "Trường giá",
    "data.key.items_without_unit_price": "Mặt hàng không có đơn giá",
    "data.key.share_of_client_items": "Tỷ lệ trong số mặt hàng của khách hàng",
    "data.key.client_share_of_class": "Tỷ lệ của khách hàng trong nhóm",
    "data.key.period": "Kỳ",
    "data.key.count": "Tổng số",
    "data.key.start": "Từ",
    "data.key.end": "Đến",

    "data.items.heading": "Tra cứu mặt hàng",
    "data.items.heading_stocking_points": "Tra cứu điểm tồn kho",
    "data.items.client": "Khách hàng",
    "data.items.item_code": "Mã hàng",
    "data.items.site": "Địa điểm",
    "data.items.lifecycle_class": "Lifecycle Class",
    "data.items.any": "tất cả",
    "data.items.look_up": "Tra cứu",
    "data.items.clear": "Xóa bộ lọc",
    "data.items.found": "Tìm thấy {total}. Trang {page}/{pages}.",

    "data.comparison.heading": "So sánh giữa các lần chạy",
    "data.comparison.need_two": "Cần ít nhất hai lần chạy phân nhóm để so sánh.",
    "data.comparison.earlier": "Lần chạy trước",
    "data.comparison.later": "Lần chạy sau",
    "data.comparison.compare": "So sánh",
    "data.comparison.loading": "Đang so sánh…",
    "data.comparison.title": (
        "Lần chạy {earlier} ({earlier_ran_at}) so với lần chạy {later} ({later_ran_at})"
    ),
    "data.comparison.not_comparable": "Không thể so sánh hai lần chạy này: {reason}",
    "data.comparison.reading.identical": (
        "Kế hoạch và các Data Source đều không khác nhau giữa hai lần chạy."
    ),
    "data.comparison.reading.plan_only": (
        "Chỉ kế hoạch khác nhau: mọi thay đổi nhóm bên dưới đều do thay đổi trong kế hoạch, "
        "không phải do dữ liệu."
    ),
    "data.comparison.reading.data_only": (
        "Chỉ các Data Source khác nhau: kế hoạch vẫn như cũ."
    ),
    "data.comparison.reading.plan_and_data": (
        "Cả kế hoạch và các Data Source đều khác nhau: Inventory Lens không thể biết mỗi "
        "bên gây ra bao nhiêu phần của một thay đổi nhóm."
    ),
    "data.comparison.plan_changes": "Thay đổi trong kế hoạch",
    "data.comparison.data_changes": "Các Data Source có khác biệt",
    "data.comparison.in_both": "Có trong cả hai lần chạy",
    "data.comparison.new_in_later": "Mới ở lần chạy sau",
    "data.comparison.gone_from_earlier": "Không còn ở lần chạy sau",
    "data.comparison.only_in_earlier": "Chỉ áp dụng ở lần chạy trước",
    "data.comparison.only_in_later": "Chỉ áp dụng ở lần chạy sau",
    "data.comparison.compared": "Đã so sánh",
    "data.comparison.changed": "Thay đổi",
    "data.comparison.unchanged": "Không đổi",
    "data.comparison.from_to": "Từ lần chạy trước (hàng) sang lần chạy sau (cột)",
    "data.comparison.cell_hint": "Chọn một con số để liệt kê các mặt hàng đó.",
    "data.comparison.show_changed": "Liệt kê các mặt hàng đã thay đổi",
    "data.comparison.items_heading": "Danh sách mặt hàng",
    "data.change.changed": "đổi nhóm",
    "data.change.new": "mới ở lần chạy sau",
    "data.change.gone": "không còn ở lần chạy sau",

    # Step reached (#101).
    "step.unreadable": "Không đọc được: {problem}",
    "step.data_update_confirmed": "Đã xác nhận cập nhật dữ liệu của {data_sources}",
    "step.to_do_again.profile_data_source": "Cần lập hồ sơ dữ liệu lại",
    "step.to_do_again.confirm_field_mapping": "Cần xác nhận lại Field Mapping",
    "step.to_do_again.confirm_ved_classes": "Cần xác nhận nhóm VED của các mặt hàng mới",
    "step.to_do_again.confirm_data_landscape": "Cần xác nhận lại Data Landscape",
    "step.to_do_again.complete_discovery": "Cần hoàn tất lại giai đoạn tìm hiểu dữ liệu",
    "step.to_do_again.draft_segmentation_plan": "Cần soạn lại kế hoạch phân nhóm",
    "step.to_do_again.confirm_segmentation_plan": "Cần xác nhận lại kế hoạch phân nhóm",
    "step.notice_not_acknowledged": "Đã tạo Workspace, chưa đồng ý với thông báo",
    "step.no_data_source": "Đã đồng ý với thông báo, chưa đăng ký Data Source nào",
    "step.field_mapping_not_confirmed": (
        "Đã đăng ký {count} Data Source, chưa xác nhận Field Mapping"
    ),
    "step.field_mapping_not_confirmed.one": (
        "Đã đăng ký 1 Data Source, chưa xác nhận Field Mapping"
    ),
    "step.data_landscape_not_confirmed": (
        "Đã xác nhận Field Mapping, chưa xác nhận Data Landscape"
    ),
    "step.discovery_not_complete": (
        "Đã xác nhận Data Landscape, chưa hoàn tất giai đoạn tìm hiểu dữ liệu"
    ),
    "step.discovery_complete": "Đã hoàn tất giai đoạn tìm hiểu dữ liệu",
    "step.segmentation_plan.draft": "đã soạn kế hoạch phân nhóm",
    "step.segmentation_plan.confirmed": "đã xác nhận kế hoạch phân nhóm",
    "step.segmentation_plan.other": "kế hoạch phân nhóm: {status}",
    "step.stale_plan": "kế hoạch đã lỗi thời",
    "step.segmentation_runs": "{count} lần chạy phân nhóm",
    "step.segmentation_runs.one": "1 lần chạy phân nhóm",
    "step.waiting.weekly_check": (
        "{files} do lần kiểm tra hằng tuần đo, đang chờ xác nhận"
    ),
    "step.waiting.measure_data_update": "{files} đã được đo, đang chờ xác nhận",
    "step.exports_not_confirmed": "{count} tệp xuất mới của {data_source} chưa được xác nhận",
    "step.engine_version_differs": (
        "lần kiểm tra hằng tuần chạy engine {recorded_version}, hiện tại là {running_version}"
    ),
}

TABLES: dict[str, dict[str, str]] = {"en": ENGLISH, "vi": VIETNAMESE}


def _columns(text: dict[str, str]) -> dict[str, str]:
    return {key.removeprefix("column."): value for key, value in text.items()
            if key.startswith("column.") and not key.endswith(".meaning")}


# The headers of a run's classes file, by column, as the workbooks' reviewed text names them
# (inventory_lens.output_text): the Data tab heads its Item tables with them. A column with
# none, such as a Combined Segmentation's, is headed by its name.
COLUMNS: dict[str, dict[str, str]] = {
    "en": _columns(output_english.TEXT), "vi": _columns(output_vietnamese.TEXT),
}


def language(code: str | None) -> str:
    """`code` if the app has that language, else the default."""
    return code if code in TABLES else DEFAULT_LANGUAGE
