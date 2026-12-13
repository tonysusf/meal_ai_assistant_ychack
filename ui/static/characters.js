// The character library: one character per person, an animal per pet.
// The art is Lindsey's: sixteen flat characters, each on its own colour block
// (ui/static/art/char-<id>.png). character(id, size) returns markup; CHARACTERS lists what can be picked.
const ART = {
  pear: ['Pear', '#06402A'], tomato: ['Tomato', '#E5200F'], carrot: ['Carrot', '#FFD31A'], blueberry: ['Blueberry', '#7FD3FF'],
  lemon: ['Lemon', '#C00F4B'], avocado: ['Avocado', '#FDB6CF'], broccoli: ['Broccoli', '#ADEBD1'], strawberry: ['Strawberry', '#FDF0D8'],
  plum: ['Plum', '#06402A'], mushroom: ['Mushroom', '#E5200F'], corn: ['Corn', '#FFD31A'], onion: ['Onion', '#7FD3FF'],
  dog: ['Dog', '#C00F4B', true], cat: ['Cat', '#FDB6CF', true], fish: ['Fish', '#06402A', true], bunny: ['Bunny', '#FDF0D8', true],
};

export const CHARACTERS = Object.entries(ART).map(([id, [name, , pet]]) => ({ id, name, pet: !!pet }));
export const DEFAULTS = { person: ['pear', 'tomato', 'blueberry', 'strawberry', 'carrot', 'avocado', 'broccoli', 'lemon'], pet: ['dog', 'cat', 'bunny', 'fish'] };

// The character a person shows as: the one they picked, else one by position.
export function characterOf(person, index = 0) {
  const pet = person.is_pet || person.kind === 'Pet';
  if (ART[person.produce] && !!ART[person.produce][2] === !!pet) return person.produce;
  const pool = pet ? DEFAULTS.pet : DEFAULTS.person;
  return pool[index % pool.length];
}

// The block colour behind a character.
export function tint(id) { return (ART[id] || ART.pear)[1]; }

// One character tile. Decorative: the name next to it carries the meaning.
export function character(id, size = 44) {
  const known = ART[id] ? id : 'pear';
  return `<img class="character" src="/art/char-${known}.png" alt="" width="${size}" height="${size}">`;
}
