import * as React from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '../../lib/utils';

const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium leading-none tracking-tight whitespace-nowrap',
  {
    variants: {
      variant: {
        default: 'bg-[var(--bg-muted)] text-[var(--fg-secondary)] border border-[var(--border-subtle)]',
        accent: 'bg-[var(--accent-soft)] text-[var(--accent)] border border-[var(--accent)]/25',
        error: 'bg-[var(--danger-soft)] text-[var(--danger)] border border-[var(--danger)]/30',
        warn: 'bg-[var(--warn-soft)] text-[var(--warn)] border border-[var(--warn)]/30',
        good: 'bg-[var(--ok-soft)] text-[var(--ok)] border border-[var(--ok)]/30',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
