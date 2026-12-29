/**
 * Máy chủ giả MẶC ĐỊNH cho bảng tổng của lần xét, số em trên Quyết định cũ và lựa chọn của Ban thư ký (S2 — `GET …/outcome`, `GET …/caps`,
 * `GET …/selections`).
 *
 * Màn lần xét theo danh sách tự tải hai route này ⇒ tệp đã bật `chanRequestRo()` không thấy request rò. Ca cần dữ liệu khác tự
 * `server.use(...)`.
 */
import { http, HttpResponse } from "msw"

import { capsGia, outcomeGia } from "../review-sessions-data"

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
const SESSION_URL = `${API_BASE_URL}/api/admission-config/review-sessions/:sessionId`

export const reviewOutcomeHandlers = [
  http.get(`${SESSION_URL}/outcome`, ({ params }) => HttpResponse.json(outcomeGia({ session_id: Number(params.sessionId) }))),
  http.get(`${SESSION_URL}/caps`, ({ params }) => HttpResponse.json(capsGia({ session_id: Number(params.sessionId) }))),
  http.get(`${SESSION_URL}/selections`, ({ params }) =>
    HttpResponse.json({ session_id: Number(params.sessionId), latest_run_id: null, items: [] }),
  ),
]
