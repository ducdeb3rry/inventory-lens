"""Vietnamese text of the workbooks, all of it in this one file for review. Each key matches
the same key in english.py, which is what each string translates. ABC, XYZ, VED, FSN, HML,
SKU-style item codes and Hits are kept as Vietnamese warehouse practice has them."""

TEXT: dict[str, str] = {
    "sheet.classes": "Phân loại",
    "sheet.glossary": "Chú giải",
    "glossary.type": "Loại",
    "glossary.term": "Thuật ngữ",
    "glossary.meaning": "Giải thích",
    "type.column": "Cột",
    "type.class": "Nhóm",
    "type.basis": "Căn cứ ABC",

    "column.client": "Khách hàng",
    "column.client.meaning": "Công ty sở hữu hàng hóa đang được lưu kho.",
    "column.item_code": "Mã hàng",
    "column.item_code.meaning": "Mã dùng để nhận diện mặt hàng của khách hàng đó.",
    "column.site": "Địa điểm",
    "column.site.meaning": (
        "Kho, trung tâm phân phối hoặc cửa hàng đang giữ hàng. Mỗi dòng là một mặt hàng "
        "tại một địa điểm."
    ),
    "column.lifecycle_class": "Lifecycle Class",
    "column.lifecycle_class.meaning": (
        "New hoặc Obsolete đối với mặt hàng có lịch sử quá ngắn hoặc đã ngừng phát sinh; "
        "để trống với các mặt hàng còn lại. Mặt hàng này bị loại khỏi những phương pháp mà "
        "kế hoạch phân nhóm đã nêu, nên các ô của phương pháp đó để trống."
    ),
    "column.abc_rank": "Thứ hạng ABC",
    "column.abc_rank.meaning": (
        "Vị trí của mặt hàng khi xếp theo căn cứ ABC từ lớn đến nhỏ. Hạng 1 là lớn nhất."
    ),
    "column.units_picked": "Số lượng đã lấy",
    "column.units_picked.meaning": (
        "Số lượng đã lấy của mặt hàng trong Look-back Window, tính theo đơn vị tính "
        "của mặt hàng."
    ),
    "column.hits": "Số dòng đơn lấy hàng (Hits)",
    "column.hits.meaning": (
        "Số dòng đơn hàng đã lấy của mặt hàng trong Look-back Window, không phụ "
        "thuộc số lượng trên dòng."
    ),
    "column.cube": "Thể tích mỗi đơn vị",
    "column.cube.meaning": "Không gian mà một đơn vị mặt hàng chiếm, tính từ kích thước của nó.",
    "column.cube_moved": "Thể tích đã lấy",
    "column.cube_moved.meaning": "Số lượng đã lấy nhân với thể tích mỗi đơn vị.",
    "column.unit_price": "Đơn giá",
    "column.unit_price.meaning": (
        "Đơn giá của mặt hàng, hoặc giá vốn đơn vị nếu dữ liệu không có đơn giá."
    ),
    "column.value": "Giá trị đã lấy",
    "column.value.meaning": "Số lượng đã lấy nhân với đơn giá.",
    "column.share": "Tỷ trọng",
    "column.share.meaning": "Phần của mặt hàng trong tổng theo căn cứ ABC.",
    "column.cumulative_share": "Tỷ trọng lũy kế",
    "column.cumulative_share.meaning": (
        "Tỷ trọng của mặt hàng cộng với tỷ trọng của mọi mặt hàng xếp trên nó. Các nhóm ABC "
        "được cắt tại nơi giá trị này chạm các ngưỡng cắt trong kế hoạch phân nhóm."
    ),
    "column.abc_class": "Nhóm ABC",
    "column.abc_class.meaning": "Nhóm của mặt hàng theo ABC: A, B hoặc C.",
    "column.xyz_mean_units_picked": "Số lượng lấy trung bình mỗi kỳ",
    "column.xyz_mean_units_picked.meaning": (
        "Số lượng lấy trung bình của mặt hàng mỗi kỳ nhu cầu trong Look-back Window."
    ),
    "column.xyz_cv": "Hệ số biến thiên (CV)",
    "column.xyz_cv.meaning": (
        "Mức nhu cầu của mặt hàng dao động từ kỳ này sang kỳ khác so với mức trung bình: độ "
        "lệch chuẩn chia cho giá trị trung bình. Càng thấp thì nhu cầu càng ổn định."
    ),
    "column.xyz_class": "Nhóm XYZ",
    "column.xyz_class.meaning": "Nhóm của mặt hàng theo XYZ: X, Y hoặc Z.",
    "column.ved_source": "Nguồn xếp nhóm VED",
    "column.ved_source.meaning": (
        "Nhóm VED của mặt hàng đến từ đâu: một quy tắc mức độ quan trọng, nhãn do chính "
        "Analyst đặt, hoặc một đề xuất đã được Analyst xác nhận."
    ),
    "column.ved_rule": "Số quy tắc VED",
    "column.ved_rule.meaning": (
        "Số thứ tự của quy tắc mức độ quan trọng đã xếp mặt hàng vào nhóm VED, khi nguồn là "
        "một quy tắc."
    ),
    "column.ved_class": "Nhóm VED",
    "column.ved_class.meaning": "Nhóm của mặt hàng theo VED: V, E hoặc D.",
    "column.fsn_weeks_picked": "Số tuần có lấy hàng",
    "column.fsn_weeks_picked.meaning": (
        "Số tuần trong Look-back Window mà mặt hàng có phát sinh lấy hàng."
    ),
    "column.fsn_frequency": "Tần suất lấy hàng",
    "column.fsn_frequency.meaning": (
        "Tỷ lệ số tuần trong Look-back Window mà mặt hàng có phát sinh lấy hàng."
    ),
    "column.fsn_class": "Nhóm FSN",
    "column.fsn_class.meaning": "Nhóm của mặt hàng theo FSN: F, S hoặc N.",
    "column.hml_unit_price": "Đơn giá (HML)",
    "column.hml_unit_price.meaning": "Đơn giá mà HML dùng để phân nhóm mặt hàng.",
    "column.hml_share_priced_above": "Tỷ lệ mặt hàng có giá cao hơn",
    "column.hml_share_priced_above.meaning": (
        "Trong số các mặt hàng có đơn giá, tỷ lệ mặt hàng có giá cao hơn mặt hàng này."
    ),
    "column.hml_class": "Nhóm HML",
    "column.hml_class.meaning": "Nhóm của mặt hàng theo HML: H, M hoặc L.",

    "class.ABC.A": "Nhóm A (ABC)",
    "class.ABC.A.meaning": (
        "Các mặt hàng chiếm phần lớn nhất trong tổng theo căn cứ ABC: những mặt hàng xếp "
        "đầu, cho đến ngưỡng cắt của nhóm A."
    ),
    "class.ABC.B": "Nhóm B (ABC)",
    "class.ABC.B.meaning": "Các mặt hàng tiếp sau nhóm A, cho đến ngưỡng cắt của nhóm B.",
    "class.ABC.C": "Nhóm C (ABC)",
    "class.ABC.C.meaning": "Các mặt hàng còn lại, chiếm phần nhỏ nhất trong tổng.",
    "class.XYZ.X": "Nhóm X (XYZ)",
    "class.XYZ.X.meaning": "Mặt hàng có nhu cầu ổn định: mức dao động thấp nhất.",
    "class.XYZ.Y": "Nhóm Y (XYZ)",
    "class.XYZ.Y.meaning": "Mặt hàng có nhu cầu dao động vừa phải.",
    "class.XYZ.Z": "Nhóm Z (XYZ)",
    "class.XYZ.Z.meaning": "Mặt hàng có nhu cầu dao động mạnh nhất.",
    "class.VED.V": "Nhóm V (VED)",
    "class.VED.V.meaning": (
        "Vital (sống còn): thiếu mặt hàng này sẽ vi phạm cam kết dịch vụ với khách hàng."
    ),
    "class.VED.E": "Nhóm E (VED)",
    "class.VED.E.meaning": (
        "Essential (thiết yếu): mặt hàng quan trọng với dịch vụ của khách hàng, nhưng có "
        "thể xoay xở trong thời gian ngắn nếu thiếu."
    ),
    "class.VED.D": "Nhóm D (VED)",
    "class.VED.D.meaning": (
        "Desirable (nên có): thiếu mặt hàng này không ảnh hưởng đến cam kết dịch vụ."
    ),
    "class.FSN.F": "Nhóm F (FSN)",
    "class.FSN.F.meaning": (
        "Fast-moving (luân chuyển nhanh): mặt hàng có lấy hàng trong phần lớn số tuần của "
        "Look-back Window."
    ),
    "class.FSN.S": "Nhóm S (FSN)",
    "class.FSN.S.meaning": (
        "Slow-moving (luân chuyển chậm): mặt hàng có lấy hàng trong một số tuần, nhưng "
        "không phải phần lớn."
    ),
    "class.FSN.N": "Nhóm N (FSN)",
    "class.FSN.N.meaning": (
        "Non-moving (không luân chuyển): mặt hàng không có lần lấy hàng nào trong "
        "Look-back Window."
    ),
    "class.HML.H": "Nhóm H (HML)",
    "class.HML.H.meaning": "High (giá cao): các mặt hàng có đơn giá cao nhất.",
    "class.HML.M": "Nhóm M (HML)",
    "class.HML.M.meaning": "Medium (giá trung bình): các mặt hàng có đơn giá ở mức giữa.",
    "class.HML.L": "Nhóm L (HML)",
    "class.HML.L.meaning": (
        "Low (giá thấp): các mặt hàng có đơn giá thấp nhất, và các mặt hàng không có đơn giá."
    ),
    "class.Lifecycle.New": "Lifecycle Class: New",
    "class.Lifecycle.New.meaning": (
        "Mặt hàng có lịch sử còn quá ngắn để phân nhóm một cách công bằng."
    ),
    "class.Lifecycle.Obsolete": "Lifecycle Class: Obsolete",
    "class.Lifecycle.Obsolete.meaning": "Mặt hàng đã lâu không phát sinh lấy hàng.",

    "combined.column": "Nhóm kết hợp {name}",
    "combined.column.meaning": (
        "Nhóm của mặt hàng trong từng phương pháp của {name}, mỗi phương pháp một chữ cái, "
        "viết liền theo đúng thứ tự đó."
    ),
    "combined.part": "{class} trong {method}",
    "combined.separator": ", ",

    "basis.term": "Căn cứ ABC: {name}",
    "basis.units_picked": "số lượng đã lấy",
    "basis.units_picked.meaning": (
        "ABC xếp hạng mặt hàng theo tỷ trọng trong tổng số lượng đã lấy."
    ),
    "basis.hits": "số dòng đơn lấy hàng (Hits)",
    "basis.hits.meaning": (
        "ABC xếp hạng mặt hàng theo tỷ trọng trong tổng số dòng đơn lấy hàng (Hits), không "
        "phụ thuộc số lượng trên dòng."
    ),
    "basis.cube_moved": "thể tích đã lấy",
    "basis.cube_moved.meaning": (
        "ABC xếp hạng mặt hàng theo tỷ trọng trong tổng thể tích đã lấy: số lượng đã lấy "
        "nhân với thể tích mỗi đơn vị."
    ),
    "basis.value": "giá trị",
    "basis.value.meaning": (
        "ABC xếp hạng mặt hàng theo tỷ trọng trong tổng giá trị đã lấy: số lượng đã lấy "
        "nhân với đơn giá."
    ),

    "value.ved_source.rule": "quy tắc",
    "value.ved_source.Analyst label": "nhãn của Analyst",
    "value.ved_source.proposal": "đề xuất",

    "sheet.class_changes": "Thay đổi nhóm",
    "column.change": "Thay đổi",
    "column.change.meaning": (
        "Cho biết nhóm của dòng này có thay đổi giữa hai lần chạy phân nhóm được so sánh "
        "hay không, hoặc dòng này chỉ có ở lần chạy sau, hoặc chỉ có ở lần chạy trước."
    ),
    "value.change.changed": "đã đổi",
    "value.change.new": "mới ở lần chạy sau",
    "value.change.gone": "không còn ở lần chạy sau",
    "changes.from": "{column}, lần chạy trước {run}",
    "changes.from.meaning": (
        "{column} trong lần chạy phân nhóm {run}, lần chạy trước trong hai lần được so sánh. "
        "Để trống khi dòng này không có trong lần chạy đó hoặc không có nhóm ở đó."
    ),
    "changes.to": "{column}, lần chạy sau {run}",
    "changes.to.meaning": (
        "{column} trong lần chạy phân nhóm {run}, lần chạy sau trong hai lần được so sánh. "
        "Để trống khi dòng này không có trong lần chạy đó hoặc không có nhóm ở đó."
    ),
}
