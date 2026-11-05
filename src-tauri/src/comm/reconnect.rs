pub const RECONNECT_WINDOW_MS: u64 = 30_000;

pub fn linear_backoff_ms(count: usize) -> Vec<u64> {
    (0..count)
        .map(|index| (500 + index as u64 * 300).min(3_000))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linear_backoff_caps_at_3s() {
        let delays = linear_backoff_ms(20);
        assert_eq!(delays[0], 500);
        assert_eq!(delays[1], 800);
        assert_eq!(delays[10], 3000);
        assert!(delays.iter().all(|delay| *delay <= 3000));
    }
}
