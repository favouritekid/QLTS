"use client"

import * as React from "react"
import { useRouter } from "next/navigation"

import { resolveFinanceReturn } from "@/lib/finance/nav-context"
import { useNavPathGate } from "@/hooks/useNavPathGate"

/**
 * Nút "Quay lại" của trang chi tiết khoản phí / hoá đơn — MỘT chỗ cho cả hai trang (lượt L2 nhóm A, A16).
 *
 * - Có `?from` hợp lệ VÀ mục "Thu học phí" đang hiện trong menu của người này ⇒ về đúng đích có kiểm soát
 *   (`resolveFinanceReturn`), nhãn nêu tên đích.
 * - Ngược lại (không có `?from`, hoặc mục ấy bị ẩn) ⇒ lùi lịch sử trình duyệt, nhãn chung "Quay lại" — không dựng lối
 *   tắt tới một mục người này không thấy.
 */
export function useFinanceReturn(from: string | null | undefined): {
  goBack: () => void
  backLabel: string
} {
  const router = useRouter()
  const canGo = useNavPathGate()
  const back = React.useMemo(() => resolveFinanceReturn(from), [from])
  const controlled = Boolean(from) && canGo(back.href)
  const goBack = React.useCallback(
    () => (controlled ? router.push(back.href) : router.back()),
    [controlled, back.href, router],
  )
  return { goBack, backLabel: controlled ? back.label : "Quay lại" }
}
