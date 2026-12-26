import type { CoverageReport, UnitCoverage } from "@/types/kpi-setup.types";
import { UnitKpiCard } from "./UnitKpiCard";

/** Đơn vị trong phân phối ngành trước, đơn vị khác có kế hoạch hoặc cán bộ ở nhóm sau. */
export function UnitSections({ report }: { report: CoverageReport }) {
  const main = report.units.filter((unit) => unit.is_distributing);
  const others = report.units.filter((unit) => !unit.is_distributing);

  const cards = (units: UnitCoverage[]) =>
    units.map((unit) => (
      // Đổi năm là một bảng khác: hộp đang mở của năm trước không được giữ lại.
      <UnitKpiCard
        key={`${report.fiscal_year}-${unit.unit_id}`}
        unit={unit}
        report={report}
      />
    ));

  return (
    <div id="unit-coverage-section" className="space-y-6">
      <section className="space-y-4">
        <h2 className="text-lg font-semibold">Đơn vị và chỉ tiêu</h2>
        {main.length > 0 ? (
          cards(main)
        ) : (
          <p className="py-4 text-sm text-muted-foreground">
            Chưa có đơn vị nào nằm trong phân phối ngành.
          </p>
        )}
      </section>
      {others.length > 0 && (
        <section className="space-y-4">
          <h2 className="text-lg font-semibold">Đơn vị khác</h2>
          <p className="text-sm text-muted-foreground">
            Không nằm trong phân phối ngành nên không tính vào phần còn thiếu ở trên.
          </p>
          {cards(others)}
        </section>
      )}
    </div>
  );
}
