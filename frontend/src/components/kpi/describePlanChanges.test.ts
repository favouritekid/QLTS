import { describe, expect, it } from "vitest";

import { describeChanges } from "./describePlanChanges";

const months = (value: number | null) => Array<number | null>(12).fill(value);

describe("describeChanges", () => {
  it("sửa số của cả kế hoạch thì ghi số cũ và số mới", () => {
    expect(
      describeChanges({
        response_time_target: { old: 2, new: 4 },
        annual_enrollment_target: { old: 100, new: 1200 },
        sla_target: { old: 85, new: 80 },
      }),
    ).toEqual([
      "Chỉ tiêu năm: 100 → 1.200",
      "Liên hệ đúng hạn: 85% → 80%",
      "Thời gian phản hồi: 2 giờ → 4 giờ",
    ]);
  });

  it("lập mới thì không có số cũ, chỉ ghi các tháng được giao", () => {
    const given = months(null);
    given[6] = 12;
    given[7] = 13;
    expect(
      describeChanges({
        annual_enrollment_target: { new: 25 },
        monthly_targets: { new: given },
      }),
    ).toEqual(["Chỉ tiêu năm: 25", "Chỉ tiêu từng tháng: T7 12; T8 13"]);
  });

  it("trả về đơn vị: chỉ ghi tháng thật sự đổi, tháng hết giao ghi rõ", () => {
    const before = months(5);
    const after = months(5);
    after[10] = null;
    after[11] = 0;
    expect(describeChanges({ monthly_targets: { old: before, new: after } })).toEqual([
      "Chỉ tiêu từng tháng: T11 5 → không giao; T12 5 → 0",
    ]);
  });

  it("số bản cũ để sót ở tháng không giao: ghi riêng, nói rõ đã bỏ", () => {
    const leftover = months(null);
    leftover[11] = 10;
    expect(
      describeChanges({ leftover_targets: { old: leftover, new: null } }),
    ).toEqual(["Số sót ở tháng không giao: T12 10 → không còn"]);
  });

  it("tỷ trọng hiện bằng phần trăm, giữ hai số lẻ", () => {
    const after = months(0.0833);
    after[7] = 0.1667;
    expect(
      describeChanges({ seasonal_weights: { old: months(0.0833), new: after } }),
    ).toEqual(["Tỷ trọng từng tháng: T8 8,33% → 16,67%"]);
  });

  it("đặt lại đúng số cũ với lý do mới: nói là giữ nguyên số ấy", () => {
    const same = { value: 20, overridden: true };
    expect(describeChanges({ "month_10.working_days": { old: same, new: same } })).toEqual([
      "Tháng 10, Ngày công: giữ 20 (đặt tay)",
    ]);
  });

  it("đặt tay mục tiêu tháng: nói rõ số nào của máy, số nào đặt tay", () => {
    expect(
      describeChanges({
        "month_10.working_days": {
          old: { value: 22, overridden: false },
          new: { value: 20, overridden: true },
        },
        "month_7.win_rate": {
          old: { value: null, overridden: false },
          new: { value: 35.5, overridden: true },
        },
        "month_7.consultations_daily": {
          old: { value: 12, overridden: false },
          new: { value: 30, overridden: true },
        },
      }),
    ).toEqual([
      "Tháng 7, Tư vấn mỗi ngày: 12 (máy tính) → 30 (đặt tay)",
      "Tháng 7, Tỷ lệ chốt (%): trống → 35,5 (đặt tay)",
      "Tháng 10, Ngày công: 22 (máy tính) → 20 (đặt tay)",
    ]);
  });

  it("hai tỷ lệ chỉ khác nhau ở số lẻ thứ hai vẫn hiện ra khác nhau", () => {
    expect(
      describeChanges({
        sla_target: { old: 82.55, new: 82.58 },
        "month_7.win_rate": {
          old: { value: 82.55, overridden: false },
          new: { value: 82.58, overridden: true },
        },
      }),
    ).toEqual([
      "Liên hệ đúng hạn: 82,55% → 82,58%",
      "Tháng 7, Tỷ lệ chốt (%): 82,55 (máy tính) → 82,58 (đặt tay)",
    ]);
  });

  it("ô lạ thì bỏ qua, không hiện tên biến cho người dùng", () => {
    expect(describeChanges({ is_active: { old: true, new: false } })).toEqual([]);
  });
});
