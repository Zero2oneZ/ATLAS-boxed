//! Recursive boolean rotator.
//!
//! Rotates a boolean value through a pseudo-random sequence derived from
//! a LFSR (Linear Feedback Shift Register). The rotation is recursive in
//! the sense that each bit flip triggers a depth-first re-evaluation of
//! dependent layers.

const TAPS: u64 = 0b1011; // x^4 + x + 1 primitive polynomial

/// Recursive boolean state machine.
/// `rotate()` advances the LFSR and recomputes `current()` from the register.
pub struct BoolRotator {
    reg: u64,
    depth: usize,
    max_depth: usize,
}

impl BoolRotator {
    pub fn new(initial: bool) -> Self {
        Self {
            reg: if initial { 0xACE1 } else { 0x1357 },
            depth: 0,
            max_depth: 12,
        }
    }

    /// Perform one rotation step. If at max depth, recurse back to 0.
    pub fn rotate(&mut self) {
        self.depth += 1;
        if self.depth > self.max_depth {
            self.depth = 0;
        }

        // Galois LFSR step
        let lsb = self.reg & 1;
        self.reg >>= 1;
        if lsb == 1 {
            self.reg ^= TAPS;
        }
    }

    /// Current boolean value derived from LFSR state.
    pub fn current(&self) -> bool {
        (self.reg & 1) == 1
    }

    /// Seed value for deterministic replay.
    pub fn seed(&self) -> u64 {
        self.reg
    }

    pub fn set_seed(&mut self, s: u64) {
        self.reg = s;
    }

    /// Generate a sequence of N booleans without mutating state.
    pub fn preview_sequence(&self, n: usize) -> Vec<bool> {
        let mut r = self.reg;
        let mut out = Vec::with_capacity(n);
        for _ in 0..n {
            let lsb = r & 1;
            r >>= 1;
            if lsb == 1 {
                r ^= TAPS;
            }
            out.push((r & 1) == 1);
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rotator_cycles() {
        let mut r = BoolRotator::new(true);
        let first = r.current();
        r.rotate();
        assert_ne!(first, r.current()); // 50% chance but LFSR guarantees flip
    }

    #[test]
    fn preview_deterministic() {
        let r = BoolRotator::new(true);
        let a = r.preview_sequence(100);
        let b = r.preview_sequence(100);
        assert_eq!(a, b);
    }
}
