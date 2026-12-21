/**
 * The agt mark, inline so it follows the page's theme.
 *
 * The shape is a rounded square with an agent tree cut out of it: one root
 * agent branching to two. It is drawn in `currentColor`, so the light and dark
 * themes (and the docs' prose colour) tint it without a second asset. The mask
 * id is constant on purpose: every instance defines the identical mask, so a
 * duplicate id resolves to the same geometry.
 */
export function Mark({
  size = 26,
  className,
}: {
  size?: number;
  className?: string;
}) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 128 128"
      role="img"
      aria-label="agt"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <defs>
        <mask id="agt-mark-tree" maskUnits="userSpaceOnUse" x="0" y="0" width="128" height="128">
          <rect width="128" height="128" fill="#fff" />
          <g fill="#000">
            <circle cx="64" cy="40" r="9" />
            <path d="M64 49V64" stroke="#000" strokeWidth="12" strokeLinecap="round" />
            <path
              d="M44 80Q44 64 64 64Q84 64 84 80"
              fill="none"
              stroke="#000"
              strokeWidth="12"
              strokeLinecap="round"
            />
            <circle cx="44" cy="86" r="8" />
            <circle cx="84" cy="86" r="8" />
          </g>
        </mask>
      </defs>
      <rect x="16" y="16" width="96" height="96" rx="30" fill="currentColor" mask="url(#agt-mark-tree)" />
    </svg>
  );
}
