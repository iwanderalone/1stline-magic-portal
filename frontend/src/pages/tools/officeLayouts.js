// How each office is laid out on the Map tab — drawn from the floor plan
// (layout/Office layout.pdf), not to scale: corridors and empty floor are
// squeezed out, but every group keeps its place relative to its neighbours.
//
// A cell sits on a CSS grid (row, col, optional span) and holds sections side
// by side. A section is a zone name (every item the import gave that zone) or
// {zone, items: [labels]} for desks of that zone that stand on their own
// (a desk dragged to another group leaves it, as its zone changes). A section that
// contains a room is drawn as that room's walls around its desks.
// Items no layout names still show, in a row at the bottom.

export const LAYOUTS = {
  // Office 703: an L — the west wing runs top to bottom, the glass rooms
  // (Strategy / CFO / Legal) stand beside its top, the meeting rooms and the
  // south wing run along the bottom.
  703: {
    cols: 3,
    cells: [
      { row: 1, col: 1, sections: ['Accountants'] },
      { row: 1, col: 2, sections: ['Strategy Director'] },
      { row: 2, col: 1, sections: [{ zone: 'Open space', items: ['desk-88', 'desk-09'] }] },
      { row: 2, col: 2, sections: ['Chief Financial Officer'] },
      { row: 3, col: 1, sections: ['Marketing and GR'] },
      { row: 3, col: 2, sections: ['Legal'] },
      { row: 4, col: 1, sections: ['Office managers'] },
      { row: 5, col: 1, sections: [{ zone: 'Open space', items: ['desk-52'] }] },
      { row: 6, col: 1, sections: ['Africa Desk'] },
      { row: 7, col: 1, sections: ['Middle East & Northern Africa (MENA)'] },
      { row: 7, col: 2, sections: ['Server rack'] },
      { row: 7, col: 3, sections: ['Meeting room 1', 'Room 05', 'Room 06', 'Room 07', 'Meeting room 2'] },
      { row: 8, col: 1, sections: ['MENA outputs'] },
      {
        row: 9, col: 1, span: 3,
        sections: [{ zone: 'Open space', items: ['desk-51'] }, 'Not linked yet', 'Desks 30–33', 'Desks 34–37',
          'International Output Editors & Video Journalists (OE & VJ)', 'Desk News Organiser & Intake', 'Verification'],
      },
    ],
  },
  // Office 702: the MCR and HR rooms at the top, Social Media and Live Desk
  // under them, the Commercial block, IT with Rack-02 by the door.
  702: {
    cols: 2,
    cells: [
      { row: 1, col: 1, sections: ['MCR'] },
      { row: 1, col: 2, sections: ['HR'] },
      { row: 2, col: 1, sections: ['Social Media'] },
      { row: 2, col: 2, sections: ['Live Desk'] },
      { row: 3, col: 1, span: 2, sections: ['Commercial Department'] },
      { row: 4, col: 1, span: 2, sections: ['IT'] },
    ],
  },
};
