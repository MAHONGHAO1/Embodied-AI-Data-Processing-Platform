import * as React from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '../../lib/utils';

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--accent)] disabled:pointer-events-none disabled:opacity-40 cursor-pointer select-none',
  {
    variants: {
      variant: {
        default: 'bg-[var(--accent)] text-[var(--accent-ink)] hover:bg-[var(--accent-strong)] font-semibold',
        secondary: 'bg-[var(--bg-elevated)] text-[var(--fg-primary)] hover:bg-[var(--bg-muted)] border border-[var(--border-subtle)]',
        outline: 'border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[var(--fg-primary)] hover:bg-[var(--bg-muted)]',
        ghost: 'text-[var(--fg-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--fg-primary)]',
        danger: 'bg-[var(--danger-soft)] text-[var(--danger)] border border-[var(--danger)]/35 hover:bg-[var(--danger)]/20',
        success: 'bg-[var(--ok-soft)] text-[var(--ok)] border border-[var(--ok)]/35 hover:bg-[var(--ok)]/20',
        warning: 'bg-[var(--warn-soft)] text-[var(--warn)] border border-[var(--warn)]/35 hover:bg-[var(--warn)]/20',
      },
      size: {
        xs: 'h-6 px-2 text-[11px]',
        sm: 'h-7 px-2.5 text-xs',
        md: 'h-8 px-3.5 text-xs',
        lg: 'h-9 px-4 text-sm',
        icon: 'h-7 w-7 p-0',
      },
    },
    defaultVariants: {
      variant: 'secondary',
      size: 'sm',
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, type = 'button', ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  ),
);
Button.displayName = 'Button';
