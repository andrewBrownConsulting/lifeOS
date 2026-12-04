export default function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true">
      <circle cx="14" cy="14" r="12" fill="none" stroke="#1C1B19" strokeWidth="2" />
      <path d="M14 2a12 12 0 0 1 10.4 18L14 14z" fill="#B4491A" />
      <path d="M24.4 20A12 12 0 0 1 3.6 20L14 14z" fill="#256B5D" />
      <path d="M3.6 20A12 12 0 0 1 14 2v12z" fill="#2F4FC4" />
    </svg>
  );
}
