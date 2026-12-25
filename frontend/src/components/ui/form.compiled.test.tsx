/**
 * Câu báo lỗi của ô nhập, chạy QUA React Compiler như bản dựng production (project `react-compiler` ở
 * vitest.config.ts). Lỗi đã gặp ở sáu biểu mẫu (đổi mật khẩu, quên mật khẩu, đăng ký, sửa hồ sơ cá nhân, hai tab
 * tra quyền): bỏ trống ô bắt buộc rồi bấm gửi thì màn hình đứng im, không hiện câu nào. `form.test.tsx` chạy mã
 * chưa biên dịch nên không thấy.
 */
import { beforeEach, describe, expect, it } from "vitest"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { useForm, type UseFormReturn } from "react-hook-form"
import * as React from "react"

import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from "./form"
import { Input } from "./input"

type Values = { reason: string; note: string }

let form: UseFormReturn<Values>
const sent: Values[] = []
const send = (values: Values) => {
  sent.push(values)
}
const innerRenders: number[] = []
function InsideForm() {
  innerRenders.push(1)
  return null
}

// Cùng khuôn với sáu biểu mẫu ấy: `useForm` và `<Form {...form}>` ở cùng một component, component ấy ĐƯỢC biên
// dịch, và không phần nào trong `<Form>` đổi khi có lỗi. (Hộp nào đưa kết quả `useMutation` vào `<Form>` thì vẽ lại
// mỗi lượt nên câu báo lỗi vẫn hiện, kể cả khi `useFormField` sai.)
function ReasonForm({ showNote = true }: { showNote?: boolean }) {
  const hostForm = useForm<Values>({ defaultValues: { reason: "", note: "" } })
  React.useEffect(() => {
    form = hostForm
  }, [hostForm])
  return (
    <Form {...hostForm}>
      <InsideForm />
      <form onSubmit={hostForm.handleSubmit(send)}>
        <FormField
          control={hostForm.control}
          name="reason"
          rules={{ required: "Vui lòng nhập lý do" }}
          render={({ field }) => (
            <FormItem>
              <FormLabel>Lý do</FormLabel>
              <FormControl>
                <Input {...field} />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />
        {showNote && (
          <FormField
            control={hostForm.control}
            name="note"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Ghi chú</FormLabel>
                <FormControl>
                  <Input {...field} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        )}
        <button type="submit">Gửi</button>
      </form>
    </Form>
  )
}

const reason = () => screen.getByLabelText("Lý do")
const note = () => screen.getByLabelText("Ghi chú")
const submit = () => fireEvent.click(screen.getByRole("button", { name: "Gửi" }))

beforeEach(() => {
  sent.length = 0
  innerRenders.length = 0
})

describe("ô nhập trên bản đã qua React Compiler", () => {
  it("đối chứng: trình biên dịch đang bật, phần trong <Form> được giữ nguyên giữa các lượt vẽ", () => {
    // Thiếu ca này thì cả tệp vẫn xanh khi project `react-compiler` lỡ thôi biên dịch.
    const { rerender } = render(<ReasonForm />)
    const before = innerRenders.length
    rerender(<ReasonForm />)
    expect(innerRenders.length).toBe(before)
  })

  it("bỏ trống ô bắt buộc rồi gửi ⇒ hiện câu báo lỗi, đánh dấu đúng ô, không gửi", async () => {
    render(<ReasonForm />)
    submit()

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("Vui lòng nhập lý do")
    expect(reason()).toHaveAttribute("aria-invalid", "true")
    expect(reason().getAttribute("aria-describedby")).toContain(alert.id)
    expect(screen.getByText("Lý do")).toHaveClass("text-destructive")
    expect(note()).toHaveAttribute("aria-invalid", "false")
    expect(sent).toEqual([])
  })

  it("nhập xong thì câu báo lỗi mất và gửi được", async () => {
    render(<ReasonForm />)
    submit()
    await screen.findByRole("alert")

    fireEvent.change(reason(), { target: { value: "Trùng phiếu" } })
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull())
    expect(reason()).toHaveAttribute("aria-invalid", "false")

    submit()
    await waitFor(() => expect(sent).toEqual([{ reason: "Trùng phiếu", note: "" }]))
  })

  it("lỗi máy chủ trả về hiện ở đúng ô được nêu", () => {
    render(<ReasonForm />)
    act(() => form.setError("note", { message: "Ghi chú quá dài" }))

    expect(screen.getByRole("alert")).toHaveTextContent("Ghi chú quá dài")
    expect(note()).toHaveAttribute("aria-invalid", "true")
    expect(reason()).toHaveAttribute("aria-invalid", "false")
  })

  it("ô mở ra sau khi biểu mẫu đã có lỗi vẫn hiện câu báo lỗi", () => {
    const { rerender } = render(<ReasonForm showNote={false} />)
    act(() => form.setError("note", { message: "Ghi chú quá dài" }))
    expect(screen.queryByRole("alert")).toBeNull()

    rerender(<ReasonForm />)
    expect(screen.getByRole("alert")).toHaveTextContent("Ghi chú quá dài")
  })
})
