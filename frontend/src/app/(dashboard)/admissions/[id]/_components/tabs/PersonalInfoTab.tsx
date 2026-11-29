"use client"

import { UseFormReturn, useWatch } from "react-hook-form"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"

import { FormField, FormItem, FormLabel, FormControl, FormMessage } from "@/components/ui/form"
import { ADMISSION_PROFILE_FIELD_LABELS } from "@/lib/admission/profile-field-labels"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Combobox } from "@/components/ui/combobox"

import { useMemo, useState } from "react"
import { type AddressMode } from "@/lib/api/administrative"
import { AdaptiveAddressSelect } from "@/components/forms/AdaptiveAddressSelect"
import type { AdmissionProfileResponse, AdmissionProfileUpdateInput } from "@/lib/zod/admissions"
import { useConfigData } from "@/lib/hooks/useConfigData"
import { useProvinces, useResolveWard } from "@/lib/hooks/useAdministrative"
import { format } from "date-fns" // Optional if needed for display, but input date handles ISO

interface PersonalInfoTabProps {
  profile: AdmissionProfileResponse
  form: UseFormReturn<AdmissionProfileUpdateInput>
  isEditable: boolean
}

export function PersonalInfoTab({ profile, form, isEditable }: PersonalInfoTabProps) {
  // Fetch dynamic categories
  const { data: ethnicities } = useConfigData("ethnicity")
  const { data: religions } = useConfigData("religion")
  const { data: nationalities } = useConfigData("nationality")
  const { data: disabilities } = useConfigData("disability_type")

  // Provinces come from administrative API, not config categories.
  // Use the legacy snapshot (63 provinces) for `place_of_birth` / `native_place`
  // because those fields store free-text province names from the applicant's
  // historical records — legacy keeps the old province set users typically
  // wrote in their birth certificates / household books.
  const { data: provinces = [] } = useProvinces("legacy")
  const provinceOptions = useMemo(
    () => provinces.map((p) => ({ value: p.name, label: p.name })),
    [provinces],
  )

  // Watch address fields for reactivity (useWatch triggers re-render on change)
  const permanentProvince = useWatch({ control: form.control, name: "permanent_province" }) || ""
  const permanentDistrict = useWatch({ control: form.control, name: "permanent_district" }) || null
  const permanentWard = useWatch({ control: form.control, name: "permanent_ward" }) || ""
  const permanentCommuneCode = useWatch({ control: form.control, name: "permanent_commune_code" }) ?? null
  const permanentResidentialGroup = useWatch({ control: form.control, name: "permanent_residential_group" }) || ""
  const permanentStreetAddress = useWatch({ control: form.control, name: "permanent_street_address" }) || ""
  // Combine ALL present address errors (province + ward + commune) into one
  // multi-line message instead of surfacing only the first: after a mode
  // switch both Tỉnh/Thành phố AND Phường/Xã go missing at once, so the officer
  // must see both. Deduped — identical messages collapse to a single line.
  const addressErrorMessage = Array.from(
    new Set(
      [
        form.formState.errors.permanent_province?.message,
        form.formState.errors.permanent_ward?.message,
        form.formState.errors.permanent_commune_code?.message,
      ].filter((m): m is string => Boolean(m)),
    ),
  ).join("\n")

  // PR-3 + Cách B: resolved CURRENT commune (2-cấp) for the picked ward, driven
  // by a React Query hook keyed on permanent_commune_code. The BE canonicalizes
  // permanent_commune_code → current on save; this hook auto-fetches both on LOAD
  // (hydrate an existing profile) and whenever the officer re-picks — no imperative
  // state. Officer always sees which current commune+province an old/legacy ward
  // maps to (+ a warning when it can't be resolved → must pick a current commune).
  const {
    data: resolvedWard,
    isLoading: resolvingWard,
    isError: resolveWardError,
  } = useResolveWard(permanentCommuneCode)

  // Address mode: local state, re-derived when profile.version changes.
  // Uses React's "adjusting state during render" pattern — no useEffect.
  // See: https://react.dev/learn/you-might-not-need-an-effect#adjusting-some-state-when-a-prop-changes
  //
  // IMPORTANT: Derive from profile prop (always fresh), NOT from useWatch
  // (which may still reflect old form values before useEffect calls form.reset).
  const [addressMode, setAddressMode] = useState<AddressMode>(
    profile.permanent_district ? "legacy" : "current",
  )
  const [prevVersion, setPrevVersion] = useState(profile.version)
  if (prevVersion !== profile.version) {
    setPrevVersion(profile.version)
    const serverMode: AddressMode = profile.permanent_district ? "legacy" : "current"
    if (addressMode !== serverMode) {
      setAddressMode(serverMode)
    }
  }

  return (
    <div className="space-y-6">
      
      {/* 1. ĐỊNH DANH & CƠ BẢN */}
      <Card>
        <CardHeader>
          <CardTitle>Thông tin cơ bản</CardTitle>
          <CardDescription>Thông tin định danh và cá nhân</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-6 md:grid-cols-2">
          {/* Họ tên */}
          <FormField
            control={form.control}
            name="full_name"
            render={({ field }) => (
              <FormItem className="col-span-2 md:col-span-1">
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.full_name}</FormLabel>
                <FormControl>
                  <Input {...field} value={field.value || ""} disabled={!isEditable} placeholder="Nhập họ và tên" autoComplete="name" />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {/* Giới tính */}
          <FormField
            control={form.control}
            name="gender"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.gender}</FormLabel>
                <Select onValueChange={field.onChange} value={field.value || ""} disabled={!isEditable}>
                  <FormControl>
                    <SelectTrigger>
                      <SelectValue placeholder="Chọn giới tính" />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent>
                    <SelectItem value="Nam">Nam</SelectItem>
                    <SelectItem value="Nữ">Nữ</SelectItem>
                    <SelectItem value="Khác">Khác</SelectItem>
                  </SelectContent>
                </Select>
                <FormMessage />
              </FormItem>
            )}
          />

          {/* Ngày sinh */}
          <FormField
            control={form.control}
            name="dob" // Zod handles date coercion
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.dob}</FormLabel>
                <FormControl>
                  <Input 
                    type="date" 
                    {...field}
                    value={field.value ? format(new Date(field.value), 'yyyy-MM-dd') : ""}
                    onChange={(e) => field.onChange(e.target.value)} 
                    disabled={!isEditable} 
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

           {/* CCCD */}
           <FormField
            control={form.control}
            name="citizen_id"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.citizen_id}</FormLabel>
                <FormControl>
                  <Input {...field} value={field.value || ""} maxLength={12} disabled={!isEditable} placeholder="VD: 001234567890" inputMode="numeric" pattern="[0-9]*" autoComplete="off" spellCheck={false} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {/* BHXH */}
          <FormField
            control={form.control}
            name="social_insurance_number"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.social_insurance_number}</FormLabel>
                <FormControl>
                  <Input {...field} value={field.value || ""} disabled={!isEditable} placeholder="VD: 0112345678" autoComplete="off" spellCheck={false} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {/* Nơi sinh */}
          <FormField
            control={form.control}
            name="place_of_birth"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.place_of_birth}</FormLabel>
                <FormControl>
                  <Combobox
                    value={field.value || ""}
                    onChange={field.onChange}
                    options={provinceOptions}
                    placeholder="Chọn tỉnh/thành phố"
                    searchPlaceholder="Tìm kiếm tỉnh/thành phố…"
                    emptyText="Không tìm thấy"
                    disabled={!isEditable}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          {/* Quê quán */}
          <FormField
            control={form.control}
            name="native_place"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.native_place}</FormLabel>
                <FormControl>
                  <Combobox
                    value={field.value || ""}
                    onChange={field.onChange}
                    options={provinceOptions}
                    placeholder="Chọn tỉnh/thành phố"
                    searchPlaceholder="Tìm kiếm tỉnh/thành phố…"
                    emptyText="Không tìm thấy"
                    disabled={!isEditable}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        </CardContent>
      </Card>

      {/* 2. LIÊN HỆ & ĐỊA CHỈ */}
      <Card>
        <CardHeader>
          <CardTitle>Liên hệ & Địa chỉ</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-6 md:grid-cols-2">
            <FormField
              control={form.control}
              name="phone"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.phone}</FormLabel>
                  <FormControl>
                    <Input {...field} value={field.value || ""} disabled={!isEditable} placeholder="VD: 0901234567" type="tel" inputMode="tel" autoComplete="tel" spellCheck={false} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <FormField
              control={form.control}
              name="email"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.email}</FormLabel>
                  <FormControl>
                    <Input {...field} value={field.value || ""} disabled={!isEditable} placeholder="VD: nguyen.van.a@example.com" type="email" inputMode="email" autoComplete="email" spellCheck={false} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            
            <div className="col-span-2 space-y-2">
              <AdaptiveAddressSelect
              label="Hộ khẩu thường trú"
              provinceValue={permanentProvince}
              districtValue={permanentDistrict}
              wardValue={permanentWard}
              // Phase E.4 KV bridge fix Finding 1: canonical code là primary
              // key của combobox. Pass code thay vì để component lookup ngược
              // từ name (tránh ambiguity 2 xã trùng tên 2 tỉnh).
              wardCodeValue={permanentCommuneCode}
              residentialGroupValue={permanentResidentialGroup}
              streetAddressValue={permanentStreetAddress}
              onProvinceChange={(value) => {
                form.setValue("permanent_province", value, { shouldDirty: true })
                if (value) {
                  form.clearErrors("permanent_province")
                } else {
                  form.setError("permanent_province", {
                    type: "address",
                    message: "Địa chỉ thường trú đang thiếu Tỉnh/Thành phố. Vui lòng chọn lại trước khi lưu hoặc nộp hồ sơ.",
                  })
                }
                // Province reset clears ward chain → mã xã canonical theo đó.
                // (useResolveWard tự clear badge khi commune_code về null.)
                form.setValue("permanent_commune_code", null, { shouldDirty: true })
              }}
              onDistrictChange={(value) => {
                form.setValue("permanent_district", value || "", { shouldDirty: true })
                form.setValue("permanent_commune_code", null, { shouldDirty: true })
              }}
              onWardChange={(value) => {
                form.setValue("permanent_ward", value, { shouldDirty: true })
                if (value) {
                  form.clearErrors("permanent_ward")
                } else {
                  form.setError("permanent_ward", {
                    type: "address",
                    message: "Địa chỉ thường trú đang thiếu Phường/Xã. Vui lòng chọn lại trước khi lưu hoặc nộp hồ sơ.",
                  })
                }
              }}
              // Phase E.4 KV bridge — engine đọc permanent_commune_code chuẩn,
              // KHÔNG đọc tên ward. PriorityTab hết phải hỏi officer gõ mã.
              // Cách B: chỉ set form value; useResolveWard(permanentCommuneCode)
              // tự fetch lại badge theo mã mới (cả lúc đổi lẫn lúc load).
              onWardCodeChange={(code) => {
                form.setValue("permanent_commune_code", code, { shouldDirty: true })
                if (code) form.clearErrors("permanent_commune_code")
              }}
              onResidentialGroupChange={(value) => form.setValue("permanent_residential_group", value)}
              onStreetAddressChange={(value) => form.setValue("permanent_street_address", value)}
              mode={addressMode}
              onModeChange={(newMode) => {
                setAddressMode(newMode)
              }}
              disabled={!isEditable}
              errorMessage={addressErrorMessage ? String(addressErrorMessage) : undefined}
            />

            {/* Commit 5 + PR-3 — Address normalized indicator. BE engine resolve
                KV qua permanent_commune_code (canonical, đã quy về xã hiện hành).
                Officer cần thấy trạng thái rõ thay vì chờ fail ở Submit/Priority. */}
            {resolvedWard?.resolved && resolvedWard.current_name ? (
              <p
                className="text-xs text-success-700 flex items-center gap-1"
                data-testid="address-resolved-current"
              >
                <span aria-hidden="true">✓</span>
                <span>
                  Đã chuẩn hóa mã xã/phường:{" "}
                  <strong>
                    {resolvedWard.current_name}
                    {resolvedWard.current_province_name
                      ? `, ${resolvedWard.current_province_name}`
                      : ""}
                  </strong>{" "}
                  — KV có thể tự xác định
                </span>
              </p>
            ) : resolvedWard && !resolvedWard.resolved ? (
              <p
                className="text-xs text-warning-700 flex items-center gap-1"
                data-testid="address-resolve-warning"
                role="alert"
              >
                <span aria-hidden="true">⚠</span>
                Xã/phường đã chọn không khớp địa giới hiện hành — vui lòng chọn lại
                xã/phường hiện tại.
              </p>
            ) : permanentCommuneCode && resolvingWard ? (
              // Đang gọi resolve-ward — KHÔNG hiện dấu ✓ xanh (tránh trấn an sai
              // khi chưa biết kết quả). Trạng thái trung tính.
              <p
                className="text-xs text-muted-foreground flex items-center gap-1"
                data-testid="address-resolving"
              >
                <span aria-hidden="true">…</span>
                Đang kiểm tra xã/phường theo địa giới hiện hành…
              </p>
            ) : permanentCommuneCode && resolveWardError ? (
              // resolve-ward lỗi mạng/5xx: KHÔNG khẳng định bằng dấu ✓ xanh, và
              // KHÔNG nói "đã lưu" (giá trị có thể còn dirty/chưa submit). Trung tính.
              <p
                className="text-xs text-warning-700 flex items-center gap-1"
                data-testid="address-resolve-error"
                role="alert"
              >
                <span aria-hidden="true">⚠</span>
                Chưa kiểm tra được xã/phường hiện hành — vui lòng tải lại trang.
              </p>
            ) : permanentCommuneCode ? (
              <p
                className="text-xs text-success-700 flex items-center gap-1"
                data-testid="address-normalized-ok"
              >
                <span aria-hidden="true">✓</span>
                Đã chuẩn hóa mã xã/phường — KV có thể tự xác định
              </p>
            ) : permanentWard ? (
              <p
                className="text-xs text-warning-700 flex items-center gap-1"
                data-testid="address-normalized-warning"
                role="alert"
              >
                <span aria-hidden="true">⚠</span>
                Địa chỉ chưa chuẩn hóa mã xã — KV có thể không tự xác định.
                Vui lòng chọn lại xã/phường từ danh mục.
              </p>
            ) : null}
            </div>
        </CardContent>
      </Card>

      {/* 3. ĐẶC ĐIỂM (Danh mục động) */}
      <Card>
        <CardHeader>
          <CardTitle>Đặc điểm nhân thân</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-6 md:grid-cols-2">
          {/* Quốc tịch */}
          <FormField
            control={form.control}
            name="nationality"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.nationality}</FormLabel>
                <FormControl>
                  <Combobox
                    value={field.value || ""}
                    onChange={field.onChange}
                    options={nationalities?.map(n => ({ value: n.code, label: n.name })) || []}
                    placeholder="Chọn quốc tịch"
                    searchPlaceholder="Tìm kiếm quốc tịch…"
                    emptyText="Không tìm thấy"
                    disabled={!isEditable}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

           {/* Dân tộc */}
           <FormField
            control={form.control}
            name="ethnicity"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.ethnicity}</FormLabel>
                <FormControl>
                  <Combobox
                    value={field.value || ""}
                    onChange={field.onChange}
                    options={ethnicities?.map(e => ({ value: e.code, label: e.name })) || []}
                    placeholder="Chọn dân tộc"
                    searchPlaceholder="Tìm kiếm dân tộc…"
                    emptyText="Không tìm thấy"
                    disabled={!isEditable}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

           {/* Tôn giáo */}
           <FormField
            control={form.control}
            name="religion"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.religion}</FormLabel>
                <FormControl>
                  <Combobox
                    value={field.value || ""}
                    onChange={field.onChange}
                    options={religions?.map(r => ({ value: r.code, label: r.name })) || []}
                    placeholder="Chọn tôn giáo"
                    searchPlaceholder="Tìm kiếm tôn giáo…"
                    emptyText="Không tìm thấy"
                    disabled={!isEditable}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

           {/* Khuyết tật */}
           <FormField
            control={form.control}
            name="disability_type"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.disability_type}</FormLabel>
                <FormControl>
                  <Combobox
                    value={field.value || ""}
                    onChange={field.onChange}
                    options={disabilities?.map(d => ({ value: d.code, label: d.name })) || []}
                    placeholder="Chọn loại khuyết tật"
                    searchPlaceholder="Tìm kiếm…"
                    emptyText="Không tìm thấy"
                    disabled={!isEditable}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        </CardContent>
      </Card>

      {/* 4. CHÍNH TRỊ */}
      <Card>
        <CardHeader>
          <CardTitle>Chính trị & Xã hội</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-6 md:grid-cols-3">
          <FormField
            control={form.control}
            name="union_entry_date"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.union_entry_date}</FormLabel>
                <FormControl>
                  <Input 
                    type="date" 
                    {...field} 
                    value={field.value ? format(new Date(field.value), 'yyyy-MM-dd') : ""}
                    onChange={(e) => field.onChange(e.target.value)} 
                    disabled={!isEditable} 
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={form.control}
            name="party_entry_date"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.party_entry_date}</FormLabel>
                <FormControl>
                  <Input 
                    type="date" 
                    {...field} 
                    value={field.value ? format(new Date(field.value), 'yyyy-MM-dd') : ""}
                    onChange={(e) => field.onChange(e.target.value)} 
                    disabled={!isEditable} 
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
          <FormField
            control={form.control}
            name="party_official_entry_date"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{ADMISSION_PROFILE_FIELD_LABELS.party_official_entry_date}</FormLabel>
                <FormControl>
                  <Input 
                    type="date" 
                    {...field} 
                    value={field.value ? format(new Date(field.value), 'yyyy-MM-dd') : ""}
                    onChange={(e) => field.onChange(e.target.value)} 
                    disabled={!isEditable} 
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        </CardContent>
      </Card>

    </div>
  )
}
