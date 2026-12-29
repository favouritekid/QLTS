/**
 * Máy chủ giả MẶC ĐỊNH cho bảng tổng của lần xét và số em trên Quyết định cũ (S2 — `GET …/outcome`, `GET …/caps`).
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
]
