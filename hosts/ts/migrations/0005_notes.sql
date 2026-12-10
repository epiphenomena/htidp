-- 12 §7: the owner's notes on a connection, as a JSON list of {id, property, value, label?, from?,
-- at}, in the order they were added; null when there are none (decisions 239 to 246). Only the
-- owner reads them: they are not on the side, in its ETag or in the vCard.
alter table connections add column notes text;
