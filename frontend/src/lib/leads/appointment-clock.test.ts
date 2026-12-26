import { describe, expect, it } from "vitest";

import cases from "@/test/fixtures/cung-gio-hen.json";

import { isSameAppointmentTime } from "./appointment-clock";

/**
 * Bảng ca dùng CHUNG với máy chủ (`Backend_FastAPI/tests/services/test_open_appointment.py` đọc đúng tệp này): hai phía so
 * giờ khác nhau thì màn hình nói một đằng, máy chủ ghi một nẻo.
 */
describe("isSameAppointmentTime", () => {
  it.each(cases)("$case", ({ a, b, same }) => {
    expect([isSameAppointmentTime(a, b), isSameAppointmentTime(b, a)]).toEqual([same, same]);
  });

  it("nhận cả giá trị của ô chọn giờ", () => {
    const picked = new Date("2030-01-10T07:30:00Z");

    expect(isSameAppointmentTime(picked, "2030-01-10T07:30:59.750Z")).toBe(true);
    expect(isSameAppointmentTime(picked, undefined)).toBe(false);
    expect(isSameAppointmentTime(undefined, null)).toBe(true);
  });
});
