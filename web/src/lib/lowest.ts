/**
 * The smallest finite value of a series and the hour it falls in. An hour with no value (NaN, or any value that is not finite) is not an hour of the series and is never the minimum.
 * When several hours share the minimum the earliest one is returned: the first of them in the year, so the answer does not depend on how the series is stored or scanned.
 * Null where no hour has a value. The value is signed: a net flow below zero is a negative number.
 */
export function lowestFinite(values: ArrayLike<number>): { value: number; hour: number } | null {
  let at = -1;
  for (let h = 0; h < values.length; h++) {
    const v = values[h]!;
    // Strictly smaller: a tie keeps the earlier hour.
    if (Number.isFinite(v) && (at < 0 || v < values[at]!)) at = h;
  }
  return at < 0 ? null : { value: values[at]!, hour: at };
}
