import * as React from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '../../lib/utils';

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg text-xs font-medium transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/40 disabled:pointer-events-none disabled:opacity-45 cursor-pointer select-none',
  {
    variants: {
      variant: {
        default: 'bg-indigo-700 text-white hover:bg-indigo-800 dark:bg-indigo-500 dark:text-white dark:hover:bg-indigo-400 shadow-2xs font-semibold',
        secondary: 'bg-[var(--bg-muted)] text-[var(--fg-primary)] hover:bg-slate-200/80 dark:hover:bg-slate-700/70 border border-[var(--border-subtle)]',
        outline: 'border border-[var(--border-strong)] bg-[var(--bg-panel)] text-[var(--fg-primary)] hover:bg-[var(--bg-muted)]',
        ghost: 'text-[var(--fg-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--fg-primary)]',
        danger: 'bg-[var(--danger-soft)] text-[var(--danger)] border border-[var(--danger)]/25 hover:bg-[var(--danger)]/15',
        success: 'bg-[var(--ok-soft)] text-[var(--ok)] border border-[var(--ok)]/25 hover:bg-[var(--ok)]/15',
        warning: 'bg-[var(--warn-soft)] text-[var(--warn)] border border-[var(--warn)]/25 hover:bg-[var(--warn)]/15',
      },
      size: {
        xs: 'h-6 px-2 text-[11px]',
        sm: 'h-7 px-2.5 text-xs',
        md: 'h-9 px-3.5 text-xs',
        lg: 'h-10 px-4 text-sm',
        icon: 'h-8 w-8 p-0',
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
