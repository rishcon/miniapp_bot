/** Значки контор (квадратные иконки самих контор: 1xBet — сайт 1xbet.kz, Winline — winline.kz, Olimpbet — olimpbet.kz). */
const ICONS: Array<{ match: RegExp; file: string; name: string }> = [
  { match: /^1x/i, file: '1xbet.png', name: '1xBet' },
  { match: /^winline/i, file: 'winline.png', name: 'Winline' },
  { match: /^olimp/i, file: 'olimpbet.svg', name: 'Olimpbet' },
];

export function bookmakerInfo(name?: string | null): { name: string; src: string | null } {
  const raw = (name ?? '').trim();
  const hit = ICONS.find((i) => i.match.test(raw));
  return {
    name: hit?.name ?? raw.replace(/\.(ru|kz|com)$/i, ''),
    src: hit ? `${import.meta.env.BASE_URL}bookmakers/${hit.file}` : null,
  };
}

/** Значок конторы; без значка — короткое название. withName — значок и название рядом. */
export function BookmakerIcon({
  name,
  size = 16,
  withName = false,
  className = '',
}: {
  name?: string | null;
  size?: number;
  withName?: boolean;
  className?: string;
}) {
  const info = bookmakerInfo(name);
  if (!info.src) return withName ? <span className={className}>{info.name}</span> : null;
  return (
    <span className={`inline-flex items-center gap-1.5 align-middle ${className}`} title={info.name}>
      <img
        src={info.src}
        alt={withName ? '' : info.name}
        width={size}
        height={size}
        className="shrink-0 rounded-[4px] object-contain"
        style={{ width: size, height: size }}
        loading="lazy"
      />
      {withName && <span>{info.name}</span>}
    </span>
  );
}
