// The character library: one flat produce character per person, an animal per pet.
// Each is one shape with two dot eyes and a smile, drawn on a 48 x 48 grid.
// character(id, size) returns SVG markup; CHARACTERS lists what can be picked.
const INK = '#141414';
const eyes = (y = 27, dx = 5.5) => `<circle cx="${24 - dx}" cy="${y}" r="1.9" fill="${INK}"/><circle cx="${24 + dx}" cy="${y}" r="1.9" fill="${INK}"/>`;
const smile = (y = 32, w = 4) => `<path d="M${24 - w} ${y}q${w} ${w} ${w * 2} 0" fill="none" stroke="${INK}" stroke-width="1.8" stroke-linecap="round"/>`;
const face = (y = 27) => eyes(y) + smile(y + 5);
const leaf = (d, fill = '#4FA65B') => `<path d="${d}" fill="${fill}"/>`;

const ART = {
  pear: { name: 'Pear', tint: 'var(--lime-tint)', art: `<path d="M24 6v6" stroke="#6B4A2B" stroke-width="2.4" stroke-linecap="round"/>${leaf('M24 9q7-6 11 0q-6 4-11 0z')}<path d="M24 11c5 0 7 4 8 9 1 4 6 7 6 14 0 7-6 10-14 10s-14-3-14-10c0-7 5-10 6-14 1-5 3-9 8-9z" fill="#B9DD5A"/>${face(29)}` },
  tomato: { name: 'Tomato', tint: '#FFD9CF', art: `<circle cx="24" cy="27" r="16" fill="#F2644B"/>${leaf('M24 13l-7-4 4 6-7 2 8 1 2 5 2-5 8-1-7-2 4-6z')}${face(28)}` },
  carrot: { name: 'Carrot', tint: '#FFE2C2', art: `${leaf('M24 14q-8-10-3-12q3 4 3 9q0-8 4-9q4 4-1 12z')}<path d="M14 16q10-5 20 0q-1 20-10 28q-9-8-10-28z" fill="#F59A3C"/>${eyes(23, 4.5)}${smile(27, 3.5)}` },
  blueberry: { name: 'Blueberry', tint: '#D7DBFA', art: `<circle cx="24" cy="26" r="17" fill="#6C7BE0"/><path d="M19 10l5 4 5-4-1 6h-8z" fill="#4350B0"/>${face(27)}` },
  lemon: { name: 'Lemon', tint: '#FFF3B8', art: `<path d="M6 26c2-11 10-16 18-16s16 5 18 16c-2 10-10 14-18 14S8 36 6 26z" fill="#F7D84A"/><circle cx="5.5" cy="26" r="2.2" fill="#F7D84A"/><circle cx="42.500" cy="26" r="2.2" fill="#F7D84A"/>${face(24)}` },
  avocado: { name: 'Avocado', tint: '#DDEBC4', art: `<path d="M24 5c6 0 8 5 9 10 1 5 6 8 6 15 0 8-7 13-15 13S9 38 9 30c0-7 5-10 6-15 1-5 3-10 9-10z" fill="#5E8C3A"/><path d="M24 10c4 0 5 4 6 8 1 4 5 6 5 12 0 6-5 9-11 9s-11-3-11-9c0-6 4-8 5-12 1-4 2-8 6-8z" fill="#D9E58A"/>${eyes(24, 4.5)}${smile(28, 3.5)}<circle cx="24" cy="35" r="2.600" fill="#8A5A2B"/>` },
  broccoli: { name: 'Broccoli', tint: '#D3EDD0', art: `<path d="M18 28h12l2 15H16z" fill="#9CCB6B"/><circle cx="14" cy="20" r="8" fill="#3F9A4E"/><circle cx="34" cy="20" r="8" fill="#3F9A4E"/><circle cx="24" cy="14" r="9" fill="#3F9A4E"/><circle cx="24" cy="23" r="8" fill="#3F9A4E"/>${eyes(34, 3.5)}${smile(37, 2.5)}` },
  strawberry: { name: 'Strawberry', tint: '#FFD3DC', art: `<path d="M8 20q0-8 16-8t16 8q0 14-16 26Q8 34 8 20z" fill="#EE4C6A"/>${leaf('M24 14l-9-5 5 7-8 1 12 2 12-2-8-1 5-7z')}<g fill="#FFE9A8"><circle cx="14" cy="30" r="1"/><circle cx="34" cy="30" r="1"/><circle cx="24" cy="39" r="1"/><circle cx="18" cy="37" r="1"/><circle cx="30" cy="37" r="1"/></g>${face(24)}` },
  eggplant: { name: 'Eggplant', tint: '#E3D3F7', art: `<path d="M24 12c9 0 13 8 13 17 0 9-6 15-13 15s-13-6-13-15c0-9 4-17 13-17z" fill="#7B4BB8"/>${leaf('M24 5v6l-8 1 5 4 3-3 3 3 5-4-8-1z')}${face(29)}` },
  mushroom: { name: 'Mushroom', tint: '#F5DDCF', art: `<path d="M17 26h14l2 14q-9 5-18 0z" fill="#F6E7D4"/><path d="M5 26C5 14 13 6 24 6s19 8 19 20z" fill="#D9603F"/><g fill="#FBEDE0"><circle cx="15" cy="17" r="3"/><circle cx="27" cy="13" r="3.4"/><circle cx="35" cy="21" r="2.4"/></g>${eyes(32, 4)}${smile(35.500, 3)}` },
  corn: { name: 'Corn', tint: '#FFF0B5', art: `<path d="M24 5c7 0 10 9 10 19s-3 18-10 18-10-8-10-18S17 5 24 5z" fill="#F6C93C"/><path d="M10 26c2 12 8 18 14 18s12-6 14-18c-3 6-8 9-14 9s-11-3-14-9z" fill="#6BAF4E"/>${eyes(20, 4)}${smile(24, 3)}` },
  onion: { name: 'Onion', tint: '#F3DCEB', art: `<path d="M24 4q2 6 0 10" stroke="#6BAF4E" stroke-width="2.600" stroke-linecap="round" fill="none"/><path d="M24 12c4 4 15 6 15 17 0 9-7 14-15 14S9 38 9 29c0-11 11-13 15-17z" fill="#C987B4"/>${face(29)}` },
  dog: { name: 'Dog', tint: 'var(--sky-tint)', pet: true, art: `<path d="M8 12q-4 10 2 18l5-12zM40 12q4 10-2 18l-5-12z" fill="#8A5A2B"/><path d="M11 22c0-8 6-13 13-13s13 5 13 13c0 12-6 20-13 20S11 34 11 22z" fill="#D9A066"/><ellipse cx="24" cy="31" rx="2.600" ry="1.900" fill="${INK}"/>${eyes(24, 6)}<path d="M20 35q4 4 8 0" fill="none" stroke="${INK}" stroke-width="1.8" stroke-linecap="round"/>` },
  cat: { name: 'Cat', tint: '#E8E0D4', pet: true, art: `<path d="M9 8l3 15 9-9zM39 8l-3 15-9-9z" fill="#8C8C96"/><path d="M10 25c0-9 6-14 14-14s14 5 14 14c0 10-6 16-14 16s-14-6-14-16z" fill="#A9A9B4"/><path d="M22.500 29h3l-1.500 2z" fill="#E58BA0"/>${eyes(25, 6)}<path d="M20 33q2 2.500 4 0q2 2.500 4 0" fill="none" stroke="${INK}" stroke-width="1.600" stroke-linecap="round"/>` },
  fish: { name: 'Fish', tint: '#CFEFF2', pet: true, art: `<path d="M34 24l10-9v18z" fill="#F08A3C"/><ellipse cx="22" cy="24" rx="17" ry="12" fill="#F7A44C"/><circle cx="14" cy="21" r="2" fill="${INK}"/><path d="M10 28q3 3 7 1" fill="none" stroke="${INK}" stroke-width="1.8" stroke-linecap="round"/><path d="M24 15q5 9 0 18" fill="none" stroke="#fff" stroke-width="2.400" opacity=".7"/>` },
  bunny: { name: 'Bunny', tint: '#F4E4EC', pet: true, art: `<path d="M15 4c4 0 6 10 5 18h-7C11 14 12 4 15 4zM33 4c-4 0-6 10-5 18h7c2-8 1-18-2-18z" fill="#F2F0EE" stroke="#D9D4CF" stroke-width="1"/><circle cx="24" cy="30" r="14" fill="#F2F0EE" stroke="#D9D4CF" stroke-width="1"/><path d="M22.500 32h3l-1.500 2z" fill="#E58BA0"/>${eyes(28, 5.5)}<path d="M21 36q3 2.500 6 0" fill="none" stroke="${INK}" stroke-width="1.600" stroke-linecap="round"/>` },
};

export const CHARACTERS = Object.entries(ART).map(([id, c]) => ({ id, name: c.name, pet: !!c.pet }));
export const DEFAULTS = { person: ['pear', 'tomato', 'carrot', 'blueberry', 'lemon', 'avocado', 'strawberry', 'broccoli'], pet: ['dog', 'cat', 'bunny', 'fish'] };

// The character a person shows as: the one they picked, else one by position.
export function characterOf(person, index = 0) {
  if (ART[person.produce]) return person.produce;
  const pool = person.is_pet || person.kind === 'Pet' ? DEFAULTS.pet : DEFAULTS.person;
  return pool[index % pool.length];
}

export function tint(id) { return (ART[id] || ART.pear).tint; }

// SVG markup for one character. Decorative: the name next to it carries the meaning.
export function character(id, size = 44) {
  const c = ART[id] || ART.pear;
  return `<svg class="character" aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 48 48">${c.art}</svg>`;
}
