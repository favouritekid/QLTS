// src/lib/zod/navigation.ts
/**
 * Zod cho hai API của menu đồng bộ quyền (lượt L2 — kế hoạch bản 4 §2.1):
 *  - API menu (`getMyNavigation`) ⇒ `{ hrefs: string[], contract: number }` — danh sách `href` mục menu người gọi được vào;
 *    `contract` phải ≥ số giao diện đòi (`REQUIRED_NAV_CONTRACT`, cổng G5 lúc chạy). Sai dạng / hợp đồng thấp ⇒ parse
 *    ĐỎ ⇒ truy vấn lỗi ⇒ menu ẩn mọi mục cần kiểm + nút "Thử lại" (fail-closed).
 *  - `GET /api/admission-config/quota-table-access` ⇒ `{ academic_year: number }` — năm bảng chỉ tiêu máy chủ đang xét.
 * Không `.strict()`: máy chủ thêm trường mới không làm vỡ giao diện cũ.
 */
import { z } from "zod"

import { REQUIRED_NAV_CONTRACT } from "@/lib/navigation/nav-contract"

export const myNavigationSchema = z
  .object({
    hrefs: z.array(z.string().startsWith("/")),
    contract: z.number().int(),
  })
  .refine((v) => v.contract >= REQUIRED_NAV_CONTRACT, {
    message: "Máy chủ trả hợp đồng menu thấp hơn số giao diện đòi",
    path: ["contract"],
  })

export type MyNavigation = z.infer<typeof myNavigationSchema>

export const quotaTableAccessSchema = z.object({
  academic_year: z.number().int(),
})

export type QuotaTableAccess = z.infer<typeof quotaTableAccessSchema>
