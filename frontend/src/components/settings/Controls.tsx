import { useLocale } from "../../i18n/Locale";
import * as RadixSelect from "@radix-ui/react-select";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import { Children, isValidElement, useState, type ReactNode } from "react";

export function SettingsSection({
  title,
  description,
  headerAction,
  children,
}: {
  title: string;
  description?: string;
  headerAction?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="settings-section">
      <header className="settings-section__header">
        <div className="settings-section__heading">
          <h2>{title}</h2>
          {headerAction}
        </div>
        {/* 标题独立表意，不再挂解释性灰字（description 保留入参兼容调用方） */}
        {void description}
      </header>
      <div className="settings-section__body">{children}</div>
    </section>
  );
}

export function SettingsField({
  label,
  help,
  children,
  htmlFor,
}: {
  label: string;
  help?: string;
  children: ReactNode;
  htmlFor?: string;
}) {
  return (
    <div className="settings-field">
      <span className="settings-field__copy">
        <label htmlFor={htmlFor}>
          <strong>{label}</strong>
        </label>
        {help ? <small>{help}</small> : null}
      </span>
      <span className="settings-field__control">{children}</span>
    </div>
  );
}

export function Select({
  id,
  value,
  onChange,
  children,
  disabled,
  ariaLabel,
}: {
  id?: string;
  value: string | number;
  onChange: (value: string) => void;
  children: ReactNode;
  disabled?: boolean;
  ariaLabel?: string;
}) {
  const [fullscreenContainer, setFullscreenContainer] = useState<Element | null>(null);
  // Radix reserves the empty string. Prefix all values so the system-default
  // audio option can continue to emit the original empty string.
  const encode = (option: string | number) => `option:${option}`;
  return (
    <RadixSelect.Root
      value={encode(value)}
      onValueChange={(next) => onChange(next.slice("option:".length))}
      onOpenChange={(open) => {
        if (open) setFullscreenContainer(document.fullscreenElement);
      }}
      disabled={disabled}
    >
      <RadixSelect.Trigger id={id} className="settings-select workspace-select" aria-label={ariaLabel}>
        <RadixSelect.Value />
        <RadixSelect.Icon asChild><ChevronDown size={15} /></RadixSelect.Icon>
      </RadixSelect.Trigger>
      <RadixSelect.Portal container={fullscreenContainer}>
        <RadixSelect.Content position="popper" align="start" sideOffset={6} collisionPadding={12} className="workspace-select-menu">
          <RadixSelect.ScrollUpButton className="workspace-select-scroll"><ChevronUp size={14} /></RadixSelect.ScrollUpButton>
          <RadixSelect.Viewport className="workspace-select-options">
            {Children.map(children, (child) => {
              if (!isValidElement<{ value: string | number; disabled?: boolean; children: ReactNode }>(child)) return null;
              return (
                <RadixSelect.Item value={encode(child.props.value)} disabled={child.props.disabled} className="workspace-select-option">
                  <RadixSelect.ItemText>{child.props.children}</RadixSelect.ItemText>
                  <RadixSelect.ItemIndicator><Check size={15} /></RadixSelect.ItemIndicator>
                </RadixSelect.Item>
              );
            })}
          </RadixSelect.Viewport>
          <RadixSelect.ScrollDownButton className="workspace-select-scroll"><ChevronDown size={14} /></RadixSelect.ScrollDownButton>
        </RadixSelect.Content>
      </RadixSelect.Portal>
    </RadixSelect.Root>
  );
}

export function Toggle({
  checked,
  onChange,
  label,
  disabled = false,
  busy = false,
  id,
  ariaDescribedBy,
  className,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  disabled?: boolean;
  busy?: boolean;
  id?: string;
  ariaDescribedBy?: string;
  className?: string;
}) {
  const blocked = disabled || busy;
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      aria-busy={busy || undefined}
      aria-describedby={ariaDescribedBy}
      className={`settings-toggle${checked ? " is-on" : ""}${
        className ? ` ${className}` : ""
      }`}
      disabled={blocked}
      onClick={() => {
        if (!blocked) onChange(!checked);
      }}
    >
      <span className="settings-toggle__thumb" />
    </button>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div className="settings-segmented" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          className={value === option.value ? "is-selected" : ""}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function Slider({
  id,
  value,
  min,
  max,
  step,
  suffix,
  onChange,
  ariaLabel,
}: {
  id?: string;
  value: number;
  min: number;
  max: number;
  step: number;
  suffix?: string;
  onChange: (value: number) => void;
  ariaLabel?: string;
}) {
  return (
    <span className="settings-slider">
      <input
        id={id}
        type="range"
        aria-label={ariaLabel}
        value={value}
        min={min}
        max={max}
        step={step}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      <output>
        {Number.isInteger(value) ? value : value.toFixed(2)}
        {suffix}
      </output>
    </span>
  );
}

export function ColorSwatches({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  const { t } = useLocale();
  const colors = ["#FFFFFF", "#4FD1C5", "#FFD54F", "#9AE66E", "#F49AB5"];
  return (
    <span className="settings-swatches">
      {colors.map((color) => (
        <button
          key={color}
          type="button"
          aria-label={color}
          aria-pressed={value.toUpperCase() === color}
          className={value.toUpperCase() === color ? "is-selected" : ""}
          onClick={() => onChange(color)}
        >
          <span
            className="settings-swatch__dot"
            style={{ backgroundColor: color }}
            aria-hidden="true"
          />
        </button>
      ))}
      <label className="settings-swatch-custom" title={t("自定义颜色")}>
        <input
          type="color"
          value={value.startsWith("#") ? value : "#ffffff"}
          onChange={(event) => onChange(event.target.value.toUpperCase())}
        />
      </label>
    </span>
  );
}
