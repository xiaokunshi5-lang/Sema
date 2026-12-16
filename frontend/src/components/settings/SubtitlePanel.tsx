import { useLocale } from "../../i18n/Locale";
import type { ReactNode } from "react";
import { AlignCenter, AlignLeft, AlignRight } from "lucide-react";
import type {
  BilingualLayoutOrder,
  SubtitleAlignment,
  SubtitleDisplayMode,
  SubtitleEmphasis,
  UserSettings,
} from "../../shared/types";
import {
  ColorSwatches,
  Segmented,
  SettingsField,
  SettingsSection,
  Slider,
  Toggle,
} from "./Controls";

export function SubtitlePanel({
  headerAction,
  draft,
  onImmediate,
}: {
  headerAction?: ReactNode;
  draft: UserSettings;
  onImmediate: (patch: Partial<UserSettings>, debounceMs?: number) => void;
}) {
  const { t } = useLocale();
  return (
    <div className="settings-panel-stack">
      <SettingsSection
        headerAction={headerAction}
        title={t("悬浮窗与沉浸模式")}
        description={t("即时同步到原生悬浮窗，无需再点击保存。")}
      >
        <SettingsField
          label={t("沉浸模式（透明穿透）")}
          help={t("隐藏底色、边框与缩放手柄；按住 Alt（macOS 为 Option）拖动悬浮窗，松开恢复穿透")}
        >
          <Toggle
            label={t("沉浸模式（透明穿透）")}
            checked={draft.overlay_immersive}
            onChange={(value) =>
              onImmediate({ overlay_immersive: value })
            }
          />
        </SettingsField>
        <SettingsField
          label={t("锁定穿透（保留底色）")}
          help={t("锁定缩放等标准态交互；按住 Alt（macOS 为 Option）拖动悬浮窗，松开恢复穿透")}
        >
          <Toggle
            label={t("锁定穿透（保留底色）")}
            checked={draft.is_overlay_locked}
            onChange={(value) =>
              onImmediate({ is_overlay_locked: value })
            }
          />
        </SettingsField>
      </SettingsSection>

      <SettingsSection
        title={t("字幕结构")}
        description={t("显示模式、分句线与行距会同步到顶部预览。")}
      >
        <SettingsField label={t("字幕模式")}>
          <Segmented<SubtitleDisplayMode>
            label={t("字幕模式")}
            value={draft.subtitle_display_mode}
            onChange={(value) => onImmediate({ subtitle_display_mode: value })}
            options={[
              { value: "translation", label: t("译文") },
              { value: "original", label: t("原文") },
              { value: "bilingual", label: t("双语") },
            ]}
          />
        </SettingsField>
        <SettingsField label={t("分句线")} help={t("在句与句之间保留清晰的节奏")}>
          <Toggle
            label={t("分句线")}
            checked={draft.show_subtitle_dividers}
            onChange={(value) => onImmediate({ show_subtitle_dividers: value })}
          />
        </SettingsField>
        <SettingsField label={t("行距")} help={t("1.00x 至 2.00x")}>
          <Slider
            ariaLabel={t("行距")}
            value={draft.line_height_multiplier}
            min={1}
            max={2}
            step={0.05}
            suffix="x"
            onChange={(value) =>
              onImmediate({ line_height_multiplier: value }, 60)
            }
          />
        </SettingsField>
        <SettingsField label={t("对齐")}>
          <Segmented<SubtitleAlignment>
            label={t("字幕对齐")}
            value={draft.subtitle_alignment}
            onChange={(value) => onImmediate({ subtitle_alignment: value })}
            options={[
              { value: "left", label: t("左") },
              { value: "center", label: t("中") },
              { value: "right", label: t("右") },
            ]}
          />
        </SettingsField>
      </SettingsSection>

      <SettingsSection title={t("字号与颜色")}>
        <SettingsField label={t("原文字号")} help={t("12 至 48 px")}>
          <Slider
            ariaLabel={t("原文字号")}
            value={draft.source_font_size}
            min={12}
            max={48}
            step={1}
            suffix=" px"
            onChange={(value) => onImmediate({ source_font_size: value }, 60)}
          />
        </SettingsField>
        <SettingsField label={t("译文字号")} help={t("12 至 48 px")}>
          <Slider
            ariaLabel={t("译文字号")}
            value={draft.target_font_size}
            min={12}
            max={48}
            step={1}
            suffix=" px"
            onChange={(value) => onImmediate({ target_font_size: value }, 60)}
          />
        </SettingsField>
        <SettingsField
          label={t("主次显示优先级")}
          help={t("仅通过字重与文字不透明度区分主次")}
        >
          <Segmented<SubtitleEmphasis>
            label={t("主次显示优先级")}
            value={draft.subtitle_emphasis}
            onChange={(value) => onImmediate({ subtitle_emphasis: value })}
            options={[
              { value: "translation_primary", label: t("译文为主") },
              { value: "source_primary", label: t("原文为主") },
              { value: "balanced", label: t("均衡对照") },
            ]}
          />
        </SettingsField>
        <SettingsField label={t("双语排版顺序")}>
          <Segmented<BilingualLayoutOrder>
            label={t("双语排版顺序")}
            value={draft.bilingual_layout_order}
            onChange={(value) =>
              onImmediate({ bilingual_layout_order: value })
            }
            options={[
              { value: "source_top", label: t("原文在上") },
              { value: "target_top", label: t("译文在上") },
            ]}
          />
        </SettingsField>
        <SettingsField
          label={t("背景不透明度")}
          help={
            draft.overlay_immersive
              ? t("沉浸模式下已去除背景底色")
              : t("仅调整背景，不影响文字")
          }
        >
          {draft.overlay_immersive ? (
            <span className="settings-slider settings-slider--disabled">
              <input
                type="range"
                aria-label={t("背景不透明度")}
                value={draft.background_opacity}
                min={1}
                max={100}
                step={1}
                disabled
              />
              <output>{draft.background_opacity}%</output>
            </span>
          ) : (
            <Slider
              ariaLabel={t("背景不透明度")}
              value={draft.background_opacity}
              min={1}
              max={100}
              step={1}
              suffix="%"
              onChange={(value) =>
                onImmediate({ background_opacity: value }, 60)
              }
            />
          )}
        </SettingsField>
        <SettingsField label={t("译文颜色")}>
          <ColorSwatches
            value={draft.subtitle_color}
            onChange={(value) => onImmediate({ subtitle_color: value })}
          />
        </SettingsField>
        <SettingsField label={t("麦克风原文颜色")}>
          <ColorSwatches
            value={draft.mic_subtitle_color}
            onChange={(value) => onImmediate({ mic_subtitle_color: value })}
          />
        </SettingsField>
        <SettingsField label={t("系统声音颜色")}>
          <ColorSwatches
            value={draft.system_subtitle_color}
            onChange={(value) => onImmediate({ system_subtitle_color: value })}
          />
        </SettingsField>
      </SettingsSection>

      <SettingsSection
        title={t("云端热词")}
        description={t("仅发送预算内的高价值词，关闭后使用无热词极简握手。")}
      >
        <SettingsField label={t("云端热词开关")}>
          <Toggle
            label={t("云端热词开关")}
            checked={draft.glossary_enabled}
            onChange={(value) => onImmediate({ glossary_enabled: value })}
          />
        </SettingsField>
        <SettingsField label={t("线预算上限")} help={t("0 至 6144 UTF-8 字节")}>
          <Slider
            ariaLabel={t("线预算上限")}
            value={draft.glossary_wire_budget_bytes}
            min={0}
            max={6144}
            step={256}
            suffix=" B"
            onChange={(value) =>
              onImmediate({ glossary_wire_budget_bytes: value }, 60)
            }
          />
        </SettingsField>
      </SettingsSection>

      <div className="settings-alignment-key" aria-hidden="true">
        <span>
          <AlignLeft size={15} /> {t("左对齐")}</span>
        <span>
          <AlignCenter size={15} /> {t("居中")}</span>
        <span>
          <AlignRight size={15} /> {t("右对齐")}</span>
      </div>
    </div>
  );
}
