import React from "react";
import {
  AbsoluteFill,
  Img,
  Sequence,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
  Easing,
} from "remotion";

// Palet sama dengan app/static/css/style.css
const C = {
  coffee: "#6F4E37",
  dark: "#2b1d16",
  deep: "#4A3428",
  accent: "#A67B5B",
  cream: "#F5F0E9",
  gold: "#B08D57",
  goldSoft: "#d8bf94",
  ink: "#3E2C23",
  inkSoft: "#7a6355",
  line: "#e4d9cc",
};
const SINTA: Record<string, [string, string]> = {
  S1: ["#4A3428", "#fff"],
  S2: ["#6F4E37", "#fff"],
  S3: ["#8a6446", "#fff"],
  S4: ["#A67B5B", "#fff"],
  S5: ["#bd946f", "#fff"],
  S6: ["#C89F7B", "#4A3428"],
};
const SERIF = 'Georgia, "Times New Roman", serif';
const SANS = '-apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';

// [mulai, durasi] tiap adegan, dalam frame @30fps
const S = {
  hook: [0, 80],
  reveal: [80, 100],
  count: [180, 90],
  search: [270, 165],
  filter: [435, 105],
  why: [540, 100],
  cta: [640, 110],
} as const;
export const DURATION = 750;

const ease = Easing.bezier(0.22, 1, 0.36, 1);
const tween = (f: number, from: number, to: number, a = 0, b = 1) =>
  interpolate(f, [from, to], [a, b], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: ease });

const useSpring = (delay = 0, damping = 14) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return spring({ frame: frame - delay, fps, config: { damping, mass: 0.8 } });
};

// Fade masuk/keluar adegan
const Scene: React.FC<{ dur: number; children: React.ReactNode; bg?: string }> = ({ dur, children, bg }) => {
  const f = useCurrentFrame();
  const o = Math.min(tween(f, 0, 10), tween(f, dur - 10, dur, 1, 0));
  return <AbsoluteFill style={{ opacity: o, background: bg }}>{children}</AbsoluteFill>;
};

const Rise: React.FC<{ delay?: number; children: React.ReactNode; style?: React.CSSProperties }> = ({ delay = 0, children, style }) => {
  const s = useSpring(delay);
  return (
    <div style={{ opacity: s, transform: `translateY(${(1 - s) * 60}px)`, ...style }}>{children}</div>
  );
};

const Eyebrow: React.FC<{ children: React.ReactNode; color?: string }> = ({ children, color = C.gold }) => (
  <div style={{ fontFamily: SANS, fontSize: 34, letterSpacing: 8, textTransform: "uppercase", color, fontWeight: 700 }}>
    {children}
  </div>
);

const Badge: React.FC<{ s: string; size?: number }> = ({ s, size = 30 }) => (
  <span
    style={{
      background: SINTA[s][0],
      color: SINTA[s][1],
      fontFamily: SANS,
      fontWeight: 800,
      fontSize: size,
      padding: `${size * 0.25}px ${size * 0.55}px`,
      borderRadius: size * 0.4,
    }}
  >
    {s}
  </span>
);

// Latar coklat gelap dengan kilau emas yang bergerak pelan
const Backdrop: React.FC = () => {
  const f = useCurrentFrame();
  const x = 50 + Math.sin(f / 60) * 15;
  const y = 35 + Math.cos(f / 80) * 10;
  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at ${x}% ${y}%, #6b4a33 0%, ${C.deep} 35%, ${C.dark} 80%)`,
      }}
    />
  );
};

/* ---------------- 1. HOOK ---------------- */
const Hook: React.FC = () => {
  const f = useCurrentFrame();
  const strike = tween(f, 38, 52);
  return (
    <Scene dur={S.hook[1]}>
      <Backdrop />
      <AbsoluteFill style={{ justifyContent: "center", padding: 110, gap: 40 }}>
        <Rise>
          <div style={{ fontFamily: SERIF, fontSize: 110, color: C.cream, lineHeight: 1.05 }}>Naskah sudah siap.</div>
        </Rise>
        <Rise delay={18}>
          <div style={{ fontFamily: SERIF, fontSize: 110, color: C.goldSoft, lineHeight: 1.05, fontStyle: "italic" }}>
            Jurnalnya di mana?
          </div>
        </Rise>
        <Rise delay={32} style={{ marginTop: 30 }}>
          <div style={{ fontFamily: SANS, fontSize: 44, color: C.line, position: "relative", display: "inline-block" }}>
            Buka 20 tab, cek akreditasi satu-satu…
            <div
              style={{
                position: "absolute",
                left: 0,
                top: "52%",
                height: 6,
                width: `${strike * 100}%`,
                background: C.gold,
              }}
            />
          </div>
        </Rise>
      </AbsoluteFill>
    </Scene>
  );
};

/* ---------------- 2. REVEAL ---------------- */
const Reveal: React.FC = () => {
  const f = useCurrentFrame();
  const fig = useSpring(0, 18);
  const glow = 0.55 + Math.sin(f / 8) * 0.1;
  const pulse = 0.5 + Math.sin(f / 5) * 0.5;
  return (
    <Scene dur={S.reveal[1]}>
      <Backdrop />
      <AbsoluteFill style={{ alignItems: "center", paddingTop: 170 }}>
        <div
          style={{
            position: "absolute",
            top: 260,
            width: 900,
            height: 900,
            borderRadius: "50%",
            background: `radial-gradient(circle, rgba(216,191,148,${glow}) 0%, rgba(176,141,87,0.15) 45%, transparent 70%)`,
            transform: `scale(${0.6 + fig * 0.4})`,
          }}
        />
        <Img
          src={staticFile("rahwana-cut.png")}
          style={{
            width: 760,
            transform: `translateY(${(1 - fig) * 260}px) scale(${0.9 + fig * 0.1})`,
            opacity: fig,
            filter: "drop-shadow(0 30px 60px rgba(0,0,0,.5))",
          }}
        />
        <div style={{ position: "absolute", bottom: 250, textAlign: "center" }}>
          <Rise delay={22}>
            <div style={{ fontFamily: SERIF, fontSize: 150, color: C.cream, letterSpacing: 24, fontWeight: 700 }}>
              RAHWANA
            </div>
          </Rise>
          <Rise delay={32}>
            <Eyebrow>Database Jurnal Ilmiah Indonesia</Eyebrow>
          </Rise>
          <Rise delay={46} style={{ marginTop: 44 }}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 16,
                fontFamily: SANS,
                fontWeight: 800,
                fontSize: 36,
                color: C.dark,
                background: C.goldSoft,
                padding: "16px 36px",
                borderRadius: 999,
                letterSpacing: 4,
              }}
            >
              <span style={{ width: 20, height: 20, borderRadius: 10, background: "#3c9a4a", opacity: 0.5 + pulse * 0.5 }} />
              SEKARANG LIVE
            </span>
          </Rise>
        </div>
      </AbsoluteFill>
    </Scene>
  );
};

/* ---------------- 3. COUNTER ---------------- */
const Counter: React.FC = () => {
  const f = useCurrentFrame();
  const n = Math.round(tween(f, 5, 55, 0, 29092));
  return (
    <Scene dur={S.count[1]} bg={C.cream}>
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", textAlign: "center", gap: 20 }}>
        <Rise>
          <Eyebrow>Satu pintu menuju</Eyebrow>
        </Rise>
        <div style={{ fontFamily: SERIF, fontSize: 240, color: C.coffee, fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
          {n.toLocaleString("id-ID")}
        </div>
        <Rise delay={20}>
          <div style={{ fontFamily: SERIF, fontSize: 72, color: C.ink, fontStyle: "italic" }}>jurnal ilmiah Indonesia</div>
        </Rise>
        <Rise delay={34} style={{ marginTop: 30 }}>
          <div style={{ fontFamily: SANS, fontSize: 40, color: C.inkSoft }}>lintas bidang ilmu · terakreditasi SINTA</div>
        </Rise>
      </AbsoluteFill>
    </Scene>
  );
};

/* ---------------- 4. SEARCH ---------------- */
const RESULTS = [
  { nama: "Media Komunikasi Teknik Sipil", penerbit: "Universitas Diponegoro", s: "S2", fee: "Gratis" },
  { nama: "Jurnal Pengembangan Kota", penerbit: "Universitas Diponegoro", s: "S2", fee: "Gratis" },
  { nama: "Jurnal Pendidikan dan Kebudayaan", penerbit: "Kemendikbudristek", s: "S2", fee: "Cek di situs" },
];
const QUERY = "teknik sipil";

const Search: React.FC = () => {
  const f = useCurrentFrame();
  const typed = QUERY.slice(0, Math.max(0, Math.floor((f - 20) / 3)));
  const caret = Math.floor(f / 8) % 2 === 0 && f < 70;
  const card = useSpring(0, 16);
  return (
    <Scene dur={S.search[1]}>
      <Backdrop />
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
        <Rise>
          <Eyebrow>Cari dalam hitungan detik</Eyebrow>
        </Rise>
        <div
          style={{
            marginTop: 60,
            width: 920,
            background: C.cream,
            borderRadius: 48,
            padding: 48,
            boxShadow: "0 40px 100px rgba(0,0,0,.45)",
            transform: `translateY(${(1 - card) * 200}px)`,
            opacity: card,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 18, marginBottom: 36 }}>
            <Img src={staticFile("rahwana-logo.png")} style={{ width: 64 }} />
            <span style={{ fontFamily: SERIF, fontSize: 44, color: C.deep, fontWeight: 700 }}>Rahwana</span>
          </div>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 20,
              background: "#fff",
              border: `3px solid ${f > 20 ? C.gold : C.line}`,
              borderRadius: 24,
              padding: "28px 32px",
              fontFamily: SANS,
              fontSize: 42,
              color: C.ink,
            }}
          >
            <span style={{ color: C.inkSoft }}>⌕</span>
            <span>
              {typed || <span style={{ color: "#b9a99b" }}>Cari nama jurnal, ISSN…</span>}
              {caret && <span style={{ color: C.gold }}>|</span>}
            </span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 24, marginTop: 36 }}>
            {RESULTS.map((r, i) => (
              <ResultCard key={r.nama} r={r} delay={75 + i * 12} />
            ))}
          </div>
        </div>
      </AbsoluteFill>
    </Scene>
  );
};

const ResultCard: React.FC<{ r: (typeof RESULTS)[number]; delay: number }> = ({ r, delay }) => {
  const s = useSpring(delay, 15);
  return (
    <div
      style={{
        background: "#fff",
        borderRadius: 24,
        padding: "28px 32px",
        border: `2px solid ${C.line}`,
        opacity: s,
        transform: `translateX(${(1 - s) * 120}px)`,
        fontFamily: SANS,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 20 }}>
        <div style={{ fontSize: 38, fontWeight: 700, color: C.ink }}>{r.nama}</div>
        <Badge s={r.s} />
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", marginTop: 12, fontSize: 30, color: C.inkSoft }}>
        <span>{r.penerbit}</span>
        <span style={{ color: r.fee === "Gratis" ? "#40632c" : C.inkSoft, fontWeight: 700 }}>{r.fee}</span>
      </div>
    </div>
  );
};

/* ---------------- 5. FILTER ---------------- */
const BIDANG = ["Teknik", "Sains", "Kedokteran", "Sosial Humaniora", "Ekonomi", "Pendidikan", "Hukum", "Pertanian"];

const Pop: React.FC<{ delay: number; children: React.ReactNode }> = ({ delay, children }) => {
  const s = useSpring(delay, 10);
  return <div style={{ transform: `scale(${s})`, opacity: Math.min(1, s * 2) }}>{children}</div>;
};

const Filter: React.FC = () => {
  const f = useCurrentFrame();
  const active = Math.floor(tween(f, 55, 95, 0, BIDANG.length - 0.01));
  return (
    <Scene dur={S.filter[1]} bg={C.cream}>
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", padding: 90, gap: 50, textAlign: "center" }}>
        <Rise>
          <Eyebrow>Filter yang tajam</Eyebrow>
          <div style={{ fontFamily: SERIF, fontSize: 96, color: C.ink, marginTop: 20, lineHeight: 1.05 }}>
            Saring dalam <em style={{ color: C.coffee }}>sekali klik</em>
          </div>
        </Rise>
        <div style={{ display: "flex", gap: 22, marginTop: 20 }}>
          {Object.keys(SINTA).map((s, i) => (
            <Pop key={s} delay={14 + i * 4}>
              <Badge s={s} size={58} />
            </Pop>
          ))}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 20, maxWidth: 900 }}>
          {BIDANG.map((b, i) => (
            <Pop key={b} delay={40 + i * 3}>
              <span
                style={{
                  display: "inline-block",
                  fontFamily: SANS,
                  fontSize: 38,
                  fontWeight: 600,
                  padding: "18px 34px",
                  borderRadius: 999,
                  border: `3px solid ${C.gold}`,
                  background: i === active ? C.coffee : "#fff",
                  color: i === active ? "#fff" : C.ink,
                }}
              >
                {b}
              </span>
            </Pop>
          ))}
        </div>
        <Rise delay={60}>
          <div style={{ fontFamily: SANS, fontSize: 40, color: C.inkSoft }}>Peringkat SINTA · bidang ilmu · biaya publikasi</div>
        </Rise>
      </AbsoluteFill>
    </Scene>
  );
};

/* ---------------- 6. KENAPA ---------------- */
const WHY = [
  ["✓", "Terkurasi", "Ditinjau admin, bukan pungutan mentah"],
  ["⌕", "Filter tajam", "SINTA, bidang, dan fee sekaligus"],
  ["✉", "Langsung terhubung", "Kontak pengelola & tautan resmi"],
];

const Why: React.FC = () => (
  <Scene dur={S.why[1]}>
    <Backdrop />
    <AbsoluteFill style={{ justifyContent: "center", padding: 100, gap: 50 }}>
      <Rise>
        <Eyebrow>Kenapa Rahwana</Eyebrow>
        <div style={{ fontFamily: SERIF, fontSize: 90, color: C.cream, marginTop: 16, lineHeight: 1.05 }}>
          Bukan sekadar daftar tautan.
        </div>
      </Rise>
      {WHY.map(([ico, t, d], i) => (
        <Rise key={t} delay={16 + i * 12}>
          <div style={{ display: "flex", alignItems: "center", gap: 40 }}>
            <div
              style={{
                width: 130,
                height: 130,
                flexShrink: 0,
                borderRadius: 36,
                border: `3px solid ${C.gold}`,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: 64,
                color: C.goldSoft,
                fontFamily: SANS,
              }}
            >
              {ico}
            </div>
            <div style={{ fontFamily: SANS }}>
              <div style={{ fontSize: 54, fontWeight: 800, color: C.cream }}>{t}</div>
              <div style={{ fontSize: 36, color: C.line, marginTop: 6 }}>{d}</div>
            </div>
          </div>
        </Rise>
      ))}
    </AbsoluteFill>
  </Scene>
);

/* ---------------- 7. CTA ---------------- */
const Cta: React.FC<{ cta: string }> = ({ cta }) => {
  const f = useCurrentFrame();
  const btn = useSpring(30, 9);
  const shine = interpolate(f, [45, 75], [-30, 130], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <Scene dur={S.cta[1] + 10}>
      <Backdrop />
      <Img
        src={staticFile("rahwana-cut.png")}
        style={{ position: "absolute", right: -160, bottom: -60, width: 760, opacity: 0.18 }}
      />
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", textAlign: "center", padding: 90, gap: 40 }}>
        <Rise>
          <Img src={staticFile("rahwana-logo.png")} style={{ width: 150 }} />
        </Rise>
        <Rise delay={8}>
          <div style={{ fontFamily: SERIF, fontSize: 110, color: C.cream, lineHeight: 1.05 }}>
            Rahwana sudah <em style={{ color: C.goldSoft }}>live.</em>
          </div>
        </Rise>
        <Rise delay={18}>
          <div style={{ fontFamily: SANS, fontSize: 46, color: C.line }}>Temukan tempat terbaik untuk publikasimu.</div>
        </Rise>
        <div
          style={{
            marginTop: 30,
            transform: `scale(${btn})`,
            position: "relative",
            overflow: "hidden",
            background: `linear-gradient(135deg, ${C.goldSoft}, ${C.gold})`,
            color: C.dark,
            fontFamily: SANS,
            fontWeight: 800,
            fontSize: 52,
            padding: "36px 70px",
            borderRadius: 999,
            boxShadow: "0 20px 60px rgba(176,141,87,.45)",
          }}
        >
          Cari Jurnal Sekarang →
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: `${shine}%`,
              width: 120,
              background: "linear-gradient(90deg, transparent, rgba(255,255,255,.6), transparent)",
              transform: "skewX(-20deg)",
            }}
          />
        </div>
        <Rise delay={40}>
          <div style={{ fontFamily: SANS, fontSize: 44, color: C.goldSoft, letterSpacing: 2, fontWeight: 600 }}>{cta}</div>
        </Rise>
      </AbsoluteFill>
    </Scene>
  );
};

export const Promo: React.FC<{ cta: string }> = ({ cta }) => (
  <AbsoluteFill style={{ background: C.dark }}>
    <Sequence from={S.hook[0]} durationInFrames={S.hook[1]}><Hook /></Sequence>
    <Sequence from={S.reveal[0]} durationInFrames={S.reveal[1]}><Reveal /></Sequence>
    <Sequence from={S.count[0]} durationInFrames={S.count[1]}><Counter /></Sequence>
    <Sequence from={S.search[0]} durationInFrames={S.search[1]}><Search /></Sequence>
    <Sequence from={S.filter[0]} durationInFrames={S.filter[1]}><Filter /></Sequence>
    <Sequence from={S.why[0]} durationInFrames={S.why[1]}><Why /></Sequence>
    <Sequence from={S.cta[0]}><Cta cta={cta} /></Sequence>
  </AbsoluteFill>
);
