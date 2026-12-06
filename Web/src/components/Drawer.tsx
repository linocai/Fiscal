import { useEffect } from "react";
import { X } from "lucide-react";

interface DrawerProps {
  open: boolean;
  title: string;
  subtitle?: string;
  width?: number;
  headerAction?: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}

export function Drawer({
  open,
  title,
  subtitle,
  width = 440,
  headerAction,
  onClose,
  children,
}: DrawerProps) {
  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="drawer-backdrop" role="presentation" onClick={onClose}>
      <aside
        className="drawer-panel"
        style={{ width }}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
      >
        <header className="drawer-header">
          <div className="drawer-title-group">
            <h3 className="drawer-title">{title}</h3>
            {subtitle && <div className="drawer-subtitle">{subtitle}</div>}
          </div>
          <div className="drawer-header-actions">
            {headerAction}
            <button
              type="button"
              className="drawer-close-btn"
              aria-label="关闭抽屉"
              onClick={onClose}
            >
              <X size={16} />
            </button>
          </div>
        </header>
        <div className="drawer-body">{children}</div>
      </aside>
    </div>
  );
}
