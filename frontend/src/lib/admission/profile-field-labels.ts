/**
 * Nhãn ô của biểu mẫu hồ sơ tuyển sinh — MỘT nguồn cho (1) nhãn đang hiện trên biểu mẫu (`PersonalInfoTab`, `PriorityInputsSection`)
 * và (2) tên ô trong thông báo "Chưa lưu được — có ô chưa đúng" khi máy chủ trả 422 kiểm dạng (bảng câu chữ 2.2, owner duyệt 26-11:
 * "tên ô lấy từ nhãn có sẵn trên biểu mẫu").
 *
 * Khoá = tên trường trong thân `PUT` hồ sơ (`AdmissionProfileUpdate`) = phần chuỗi của `loc` sau `body`. Ô KHÔNG có ở đây (vd ô trong
 * danh sách gia đình / quá trình học, ô địa chỉ) ⇒ thông báo gộp vào "và {n} ô khác" hoặc dùng câu 2.3 — không đoán tên.
 */
export const ADMISSION_PROFILE_FIELD_LABELS = {
  full_name: "Họ và tên",
  gender: "Giới tính",
  dob: "Ngày sinh",
  citizen_id: "CCCD/CMND",
  social_insurance_number: "Số BHXH (nếu có)",
  place_of_birth: "Nơi sinh",
  native_place: "Quê quán",
  phone: "Số điện thoại",
  email: "Email",
  nationality: "Quốc tịch",
  ethnicity: "Dân tộc",
  religion: "Tôn giáo",
  disability_type: "Loại khuyết tật (nếu có)",
  union_entry_date: "Ngày vào Đoàn",
  party_entry_date: "Ngày vào Đảng (Dự bị)",
  party_official_entry_date: "Ngày vào Đảng (Chính thức)",
  cultural_education_level: "Trình độ văn hóa",
  vocational_qualification: "Trình độ nghề",
} as const satisfies Record<string, string>

export type AdmissionProfileLabeledField = keyof typeof ADMISSION_PROFILE_FIELD_LABELS
