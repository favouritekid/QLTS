/**
 * Bảng DUY NHẤT về phương thức liên hệ của một lượt tư vấn: nhãn, biểu tượng, màu.
 *
 * Mọi nơi chọn hoặc hiển thị phương thức đều lấy từ đây. Trước đây mỗi màn giữ
 * một danh sách riêng, nên thêm một phương thức là có nơi hiện mã thô và có form
 * không cho lưu.
 *
 * Khớp `ConsultationMethodEnum` ở backend, cộng `system` (máy tự ghi).
 */
import {
  Clock,
  Mail,
  MessageCircle,
  MessageSquare,
  Phone,
  PhoneCall,
  User,
  Video,
  type LucideIcon,
} from "lucide-react";
import type { ConsultationMethod } from "@/types/lead.types";

export interface ConsultationMethodMeta {
  label: string;
  icon: LucideIcon;
  /** Màu chữ / biểu tượng. */
  color: string;
  /** Màu nền nhạt đi kèm. */
  bg: string;
  /** Viền quanh biểu tượng trên dòng thời gian. */
  ring: string;
}

const CONSULTATION_METHOD_META: Record<ConsultationMethod, ConsultationMethodMeta> = {
  phone: {
    label: "Gọi điện",
    icon: Phone,
    color: "text-success-600",
    bg: "bg-success-100",
    ring: "ring-success-200",
  },
  zalo: {
    label: "Zalo",
    icon: MessageCircle,
    color: "text-blue-600",
    bg: "bg-blue-100",
    ring: "ring-blue-200",
  },
  sms: {
    label: "SMS",
    icon: MessageSquare,
    color: "text-cyan-600",
    bg: "bg-cyan-100",
    ring: "ring-cyan-200",
  },
  video_call: {
    label: "Video",
    icon: Video,
    color: "text-purple-600",
    bg: "bg-purple-100",
    ring: "ring-purple-200",
  },
  email: {
    label: "Email",
    icon: Mail,
    color: "text-info-600",
    bg: "bg-info-100",
    ring: "ring-info-200",
  },
  in_person: {
    label: "Gặp mặt",
    icon: User,
    color: "text-amber-600",
    bg: "bg-amber-100",
    ring: "ring-amber-200",
  },
  system: {
    label: "Hệ thống tự đóng",
    icon: Clock,
    color: "text-slate-500",
    bg: "bg-slate-100",
    ring: "ring-slate-200",
  },
};

const UNKNOWN_METHOD_META: ConsultationMethodMeta = {
  label: "Tư vấn",
  icon: PhoneCall,
  color: "text-muted-foreground",
  bg: "bg-muted",
  ring: "ring-border",
};

/** Phương thức cán bộ được chọn, đúng thứ tự hiển thị. KHÔNG có `system`. */
export const SELECTABLE_CONSULTATION_METHODS = [
  "phone",
  "zalo",
  "sms",
  "video_call",
  "email",
  "in_person",
] as const satisfies readonly ConsultationMethod[];

export type SelectableConsultationMethod = (typeof SELECTABLE_CONSULTATION_METHODS)[number];

export const DEFAULT_CONSULTATION_METHOD: SelectableConsultationMethod = "phone";

/**
 * Nhãn + biểu tượng của một phương thức. Giá trị lạ hoặc trống ⇒ "Tư vấn", không
 * bao giờ trả mã thô. `video` là cách ghi cũ của `video_call`.
 */
export function getConsultationMethodMeta(
  method: string | null | undefined
): ConsultationMethodMeta {
  const key = method === "video" ? "video_call" : method;
  if (key && Object.hasOwn(CONSULTATION_METHOD_META, key)) {
    return CONSULTATION_METHOD_META[key as ConsultationMethod];
  }
  return UNKNOWN_METHOD_META;
}
