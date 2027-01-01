import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, createEvent, fireEvent, render, screen } from "@testing-library/react"
import { renderToString } from "react-dom/server"

import { Button } from "@/components/ui/button"

import { PhoneCopyButton, PhoneLink } from "./PhoneLink"

vi.mock("@/lib/clipboard", () => ({ copyToClipboard: vi.fn() }))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
import { toast } from "sonner"
import { copyToClipboard } from "@/lib/clipboard"

const copy = vi.mocked(copyToClipboard)

// Chỉ trả `true` cho ĐÚNG biểu thức con trỏ: hỏi bề rộng màn hình hay gõ sai biểu thức đều ra máy chạm ở ca máy chuột.
function setPointer(kind: "mouse" | "touch") {
  window.matchMedia = ((query: string) => ({
    matches: kind === "mouse" && query === "(hover: hover) and (pointer: fine)",
    media: query,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    dispatchEvent: () => false,
  })) as Window["matchMedia"]
}

/** Bấm và cho biết thành phần có chặn hành vi mặc định (mở trình gọi) không. */
async function click(element: HTMLElement) {
  const event = createEvent.click(element)
  await act(async () => {
    fireEvent(element, event)
  })
  return event.defaultPrevented
}

beforeEach(() => {
  vi.clearAllMocks()
  copy.mockResolvedValue(true)
})
const originalMatchMedia = window.matchMedia
afterEach(() => {
  window.matchMedia = originalMatchMedia
})

const NAME = "Nguyễn Văn Thử"

describe("PhoneLink — máy chuột", () => {
  beforeEach(() => setPointer("mouse"))

  it("bấm vào số là chép số liền, không mở trình gọi, không chạy onDial", async () => {
    const onDial = vi.fn()
    render(<PhoneLink phone="0900 123.456" contactName={NAME} onDial={onDial} />)
    const link = screen.getByRole("link")
    expect(link).toHaveAttribute("href", "tel:0900123456")
    expect(await click(link)).toBe(true)
    expect(copy).toHaveBeenCalledWith("0900123456")
    expect(onDial).not.toHaveBeenCalled()
  })

  it("số tách nhóm, nhãn nói là chép, báo đã chép", async () => {
    render(<PhoneLink phone="0900123456" contactName={NAME} />)
    const link = screen.getByRole("link", { name: `Chép số của ${NAME}, 0900 123 456` })
    expect(link).toHaveTextContent(/^0900 123 456$/)
    expect(link.querySelector("svg")).toBeNull()
    expect(link).not.toHaveClass("min-h-11")
    await click(link)
    expect(toast.success).toHaveBeenCalledWith("Đã chép 0900 123 456")
  })

  it("showAction hiện chữ Chép và biểu tượng chép", () => {
    render(<PhoneLink phone="0900123456" contactName={NAME} showAction />)
    const link = screen.getByRole("link")
    expect(link).toHaveTextContent("Chép 0900 123 456")
    expect(link.querySelector("svg")).toHaveClass("lucide-copy")
  })

  it("chép hỏng thì báo, không báo đã chép", async () => {
    copy.mockResolvedValue(false)
    render(<PhoneLink phone="0900123456" contactName={NAME} />)
    await click(screen.getByRole("link"))
    expect(toast.error).toHaveBeenCalledWith("Không thể chép số")
    expect(toast.success).not.toHaveBeenCalled()
  })

  it("không vẽ nút chép cạnh số", () => {
    const { container } = render(<PhoneCopyButton phone="0900123456" contactName={NAME} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe("PhoneLink — máy chạm", () => {
  beforeEach(() => setPointer("touch"))

  it("để máy tự gọi và chạy onDial, không chép", async () => {
    const onDial = vi.fn()
    render(<PhoneLink phone="0900123456" contactName={NAME} onDial={onDial} />)
    const link = screen.getByRole("link", { name: `Gọi ${NAME}, 0900 123 456` })
    expect(link).toHaveClass("min-h-11")
    expect(await click(link)).toBe(false)
    expect(onDial).toHaveBeenCalledTimes(1)
    expect(copy).not.toHaveBeenCalled()
  })

  it("showAction hiện chữ Gọi và biểu tượng gọi", () => {
    render(<PhoneLink phone="0900123456" contactName={NAME} showAction />)
    const link = screen.getByRole("link")
    expect(link).toHaveTextContent("Gọi 0900 123 456")
    expect(link.querySelector("svg")).toHaveClass("lucide-phone")
  })

  it("nút chép cạnh số chép số liền", async () => {
    render(<PhoneCopyButton phone="0900 123 456" contactName={NAME} />)
    await click(screen.getByRole("button", { name: `Chép số của ${NAME}, 0900 123 456` }))
    expect(copy).toHaveBeenCalledWith("0900123456")
    expect(toast.success).toHaveBeenCalled()
  })

  it("nút chép hiện dấu tích hai giây khi chép được, chép hỏng thì không", async () => {
    vi.useFakeTimers()
    try {
      render(<PhoneCopyButton phone="0900123456" contactName={NAME} />)
      const button = screen.getByRole("button")
      const isTicked = () => button.querySelector(".lucide-check") !== null
      copy.mockResolvedValueOnce(false)
      await click(button)
      expect(isTicked()).toBe(false)

      await click(button)
      expect(isTicked()).toBe(true)
      act(() => void vi.advanceTimersByTime(1999))
      expect(isTicked()).toBe(true)
      act(() => void vi.advanceTimersByTime(1))
      expect(isTicked()).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it("cắm thêm chuột khi trang đang mở: số đổi ngay từ gọi sang chép", () => {
    const listeners: (() => void)[] = []
    const touch = window.matchMedia
    window.matchMedia = (query) =>
      ({ ...touch(query), addEventListener: (_event: string, run: () => void) => listeners.push(run) }) as unknown as MediaQueryList
    render(<PhoneLink phone="0900123456" contactName={NAME} />)
    expect(screen.getByRole("link")).toHaveAccessibleName(/^Gọi /)

    setPointer("mouse")
    act(() => listeners.forEach((run) => run()))

    expect(screen.getByRole("link")).toHaveAccessibleName(/^Chép /)
  })
})

describe("PhoneLink — chung", () => {
  it("máy chủ không biết loại con trỏ: dựng bản máy chạm", () => {
    setPointer("mouse")
    expect(renderToString(<PhoneLink phone="0900123456" contactName={NAME} />)).toContain('aria-label="Gọi ')
  })

  it.each(["mouse", "touch"] as const)("cú bấm không lan ra ngoài (%s), cả số lẫn nút chép", async (kind) => {
    setPointer(kind)
    const outer = vi.fn()
    render(
      <div onClick={outer}>
        <PhoneLink phone="0900123456" contactName={NAME} />
        <PhoneCopyButton phone="0900123456" contactName={NAME} />
      </div>,
    )
    await click(screen.getByRole("link"))
    const button = screen.queryByRole("button")
    if (button) await click(button)
    expect(outer).not.toHaveBeenCalled()
  })

  it("không kéo được", () => {
    render(<PhoneLink phone="0900123456" contactName={NAME} />)
    expect(screen.getByRole("link")).toHaveAttribute("draggable", "false")
  })

  it.each(["mouse", "touch"] as const)("số không gọi được thì chỉ hiện chữ và cho chép (%s)", async (kind) => {
    setPointer(kind)
    const onDial = vi.fn()
    const phone = "0900123456 / 0900123457"
    const { container } = render(<PhoneLink phone={phone} contactName={NAME} onDial={onDial} />)
    expect(container.querySelector("a")).toBeNull()
    await click(screen.getByRole("button", { name: `Chép số của ${NAME}, ${phone}` }))
    expect(copy).toHaveBeenCalledWith(phone)
    expect(onDial).not.toHaveBeenCalled()
  })

  it.each([null, ""])("không có số (%j) thì không vẽ gì", (phone) => {
    const { container } = render(
      <>
        <PhoneLink phone={phone} contactName={NAME} />
        <PhoneCopyButton phone={phone} contactName={NAME} />
      </>,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it.each([
    ["0900123456", "link"],
    ["0900123456 / 0900123457", "button"],
  ])("trong Button asChild (%s): nhận ref, className, onClick của Button", async (phone, role) => {
    setPointer("touch")
    const ref = { current: null as HTMLButtonElement | null }
    const onClick = vi.fn()
    render(
      <Button asChild ref={ref} className="lop-cua-nut" onClick={onClick}>
        <PhoneLink phone={phone} contactName={NAME} showAction />
      </Button>,
    )
    const element = screen.getByRole(role)
    expect(ref.current).toBe(element)
    expect(element).toHaveClass("lop-cua-nut")
    expect(element).toHaveAttribute("data-slot", "button")
    await click(element)
    expect(onClick).toHaveBeenCalledTimes(1)
  })
})
