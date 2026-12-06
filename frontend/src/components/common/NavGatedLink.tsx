"use client"

import type { ReactNode } from "react"
import Link from "next/link"

import { useNavPathGate } from "@/hooks/useNavPathGate"

/**
 * Liên kết nằm GIỮA một câu chữ tới một mục menu (lượt L2 nhóm A — A17, A18): mục ấy đang hiện trong menu của người
 * này ⇒ `Link`; không ⇒ chữ thường (giữ nguyên nội dung để câu không gãy, không mang `data-testid` của liên kết).
 */
export function NavGatedLink({
  href,
  className,
  testId,
  children,
}: {
  href: string
  className?: string
  testId?: string
  children: ReactNode
}) {
  const canGo = useNavPathGate()
  if (!canGo(href)) return <span>{children}</span>
  return (
    <Link href={href} className={className} data-testid={testId}>
      {children}
    </Link>
  )
}
