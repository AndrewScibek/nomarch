//! Store each UUID once, in first-observation order. The table contains only
//! sequence numbers. A resize moves those small numbers, never the records.
//! Removing the oldest page leaves every surviving sequence number valid.
use hashbrown::{hash_table::Entry, HashTable};
use std::collections::{HashSet, VecDeque};
use std::hash::{BuildHasher, RandomState};
use uuid::Uuid;

// Bound slack to less than one page at each end of a rolling window. Pages
// are allocated lazily, independently of the configured ID limit.
const PAGE: usize = 1024;

struct Record {
    id: Uuid,
    mask: u32,
    // Keep all 64 bits of the keyed hash for growth and expiry. Storing its
    // native bytes avoids padding this 28-byte record to 32 bytes on 64-bit.
    hash: [u8; 8],
}

impl Record {
    fn hash(&self) -> u64 {
        u64::from_ne_bytes(self.hash)
    }
}

#[derive(Default)]
pub(super) struct Window {
    hashes: RandomState,
    index: HashTable<usize>,
    pages: VecDeque<Vec<Record>>,
    first: usize,
}

impl Window {
    pub(super) fn len(&self) -> usize {
        self.index.len()
    }

    // The first page may have a dead prefix. Subtract its aligned origin
    // using modular arithmetic so a long-running processor can wrap usize.
    // Only live positions enter the index and PAGE divides the counter range.
    fn location(first: usize, position: usize) -> (usize, usize) {
        let origin = first - first % PAGE;
        (position.wrapping_sub(origin) / PAGE, position % PAGE)
    }

    // The sole consumer can check and apply without another producer
    // changing the window in between. Count distinct new IDs only when
    // the raw batch length exceeds the remaining room.
    pub(super) fn fits(&self, ids: &[Uuid], limit: usize) -> bool {
        let available = limit.saturating_sub(self.len());
        if ids.len() <= available {
            return true;
        }
        let end = self.first.wrapping_add(self.len());
        let mut next = end;
        let mut new = HashSet::new();
        for id in ids {
            // Ordered retries are especially common once a pipeline is full.
            if next != end {
                let (p, i) = Self::location(self.first, next);
                if self.pages[p][i].id == *id {
                    next = next.wrapping_add(1);
                    continue;
                }
            }
            if let Some(position) = self.find(id, self.hashes.hash_one(id)) {
                next = position.wrapping_add(1);
            } else if available == 0 || (new.insert(id) && new.len() > available) {
                return false;
            }
        }
        true
    }

    fn find(&self, id: &Uuid, hash: u64) -> Option<usize> {
        self.index
            .find(hash, |&position| {
                let (p, i) = Self::location(self.first, position);
                self.pages[p][i].id == *id
            })
            .copied()
    }

    // Rebuild in arrival order. Following the old table's random positions
    // to recover hashes would turn a sequential scan into a cache miss per ID.
    fn rebuild(&mut self, capacity: usize) {
        self.index = HashTable::with_capacity(capacity);
        let mut position = self.first;
        for page in &self.pages {
            for record in &page[position % PAGE..] {
                self.index.insert_unique(record.hash(), position, |_| {
                    unreachable!("pre-sized for all live records")
                });
                position = position.wrapping_add(1);
            }
        }
    }

    // Services often forward an entire batch in its original order. Once
    // the index finds a record, compare the next UUID directly with its
    // successor. Reordering, retries and gaps fall back to an exact lookup.
    // No hint survives the batch, so expiry cannot invalidate it.
    pub(super) fn observe(&mut self, ids: Vec<Uuid>, mut visit: impl FnMut(Uuid, &mut u32)) {
        let mut next = self.first.wrapping_add(self.len());
        for id in ids {
            if next != self.first.wrapping_add(self.len()) {
                let (p, i) = Self::location(self.first, next);
                let record = &mut self.pages[p][i];
                if record.id == id {
                    visit(id, &mut record.mask);
                    next = next.wrapping_add(1);
                    continue;
                }
            }
            let (position, mask) = self.mask_or_insert(id);
            next = position.wrapping_add(1);
            visit(id, mask);
        }
    }

    fn mask_or_insert(&mut self, id: Uuid) -> (usize, &mut u32) {
        let hash = self.hashes.hash_one(id);
        let first = self.first;
        if self.len() == self.index.capacity() {
            // At capacity even a retry could otherwise grow the table.
            if let Some(position) = self.find(&id, hash) {
                let (p, i) = Self::location(first, position);
                return (position, &mut self.pages[p][i].mask);
            }
            self.rebuild((self.len() * 2).max(8));
        }
        let position = first.wrapping_add(self.len());
        let pages = &mut self.pages;
        match self.index.entry(
            hash,
            |&slot| {
                let (p, i) = Self::location(first, slot);
                pages[p][i].id == id
            },
            |&slot| {
                let (p, i) = Self::location(first, slot);
                pages[p][i].hash()
            },
        ) {
            Entry::Occupied(entry) => {
                let (p, i) = Self::location(first, *entry.get());
                (*entry.get(), &mut pages[p][i].mask)
            }
            Entry::Vacant(entry) => {
                entry.insert(position);
                if position.is_multiple_of(PAGE) {
                    pages.push_back(Vec::with_capacity(PAGE));
                }
                let page = pages.back_mut().unwrap();
                page.push(Record {
                    id,
                    mask: 0,
                    hash: hash.to_ne_bytes(),
                });
                (position, &mut page.last_mut().unwrap().mask)
            }
        }
    }

    // Visit a prefix exactly once. A large drain is cheaper to handle by
    // indexing its few survivors than by probing for every outgoing record.
    pub(super) fn drain(&mut self, count: usize, mut visit: impl FnMut(Uuid, u32)) {
        let left = self.len() - count;
        let rebuild = count > left * 2;
        let mut remaining = count;
        while remaining > 0 {
            let page = self.pages.front().unwrap();
            let start = self.first % PAGE;
            let take = remaining.min(page.len() - start);
            for record in &page[start..start + take] {
                if !rebuild {
                    let first = self.first;
                    self.index
                        .find_entry(record.hash(), |&slot| slot == first)
                        .expect("live position in index")
                        .remove();
                }
                visit(record.id, record.mask);
                self.first = self.first.wrapping_add(1);
            }
            if start + take == page.len() {
                self.pages.pop_front();
            }
            remaining -= take;
        }
        if left == 0 {
            self.clear();
        } else if rebuild {
            self.rebuild(left * 2);
        }
    }

    pub(super) fn clear(&mut self) {
        self.pages.clear();
        self.index.clear();
        self.first = 0;
    }

    // Use the allocated bucket count because tombstones can reduce usable
    // capacity without returning any memory after a burst.
    pub(super) fn trim(&mut self) {
        if self.index.num_buckets() > 4096.max(self.len() * 4) {
            // Leave 50% headroom. After reserving hashbrown's empty buckets
            // and rounding up to a power of two this still fits in fewer
            // than four buckets per record, so the next idle tick is cheap.
            self.rebuild(self.len() + self.len() / 2);
        }
        if self.pages.capacity() > 16.max(self.pages.len() * 4) {
            self.pages.shrink_to(self.pages.len() * 2);
        }
    }

    #[cfg(test)]
    pub(super) fn is_empty(&self) -> bool {
        self.index.is_empty() && self.pages.is_empty()
    }

    #[cfg(test)]
    pub(super) fn capacity(&self) -> usize {
        self.index.capacity()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sequence_wrap_and_partial_pages_survive_rebuilds() {
        assert_eq!(std::mem::size_of::<Record>(), 28);
        assert!(PAGE.is_power_of_two());
        let mut window = Window {
            first: usize::MAX - PAGE + 1,
            ..Window::default()
        };
        let id = |i: usize| Uuid::from_u128(i as u128);
        let n = PAGE * 3 + 77;
        for i in 0..n {
            *window.mask_or_insert(id(i)).1 = i as u32 + 1;
        }
        let mut replay: Vec<_> = (0..n).map(id).collect();
        assert!(window.fits(&replay, n));
        replay[PAGE] = id(n);
        assert!(!window.fits(&replay, n));
        assert!(window.fits(&replay, n + 1));
        let mut next = 0;
        for count in [81, PAGE, PAGE + 779] {
            window.drain(count, |uuid, mask| {
                assert_eq!((uuid, mask), (id(next), next as u32 + 1));
                next += 1;
            });
            assert!(!window.fits(&[id(next - 1)], window.len()));
            assert!(window.fits(&[id(next)], window.len()));
            assert_eq!(window.len(), n - next);
            for i in next..n {
                assert_eq!(*window.mask_or_insert(id(i)).1, i as u32 + 1);
            }
        }
        assert_eq!(window.pages.len(), 2);
        window.clear();
        assert_eq!(*window.mask_or_insert(id(n - 1)).1, 0);
    }

    #[test]
    fn trim_always_reduces_an_oversized_table() {
        let mut window = Window::default();
        for i in 0..2000 {
            window.mask_or_insert(Uuid::from_u128(i));
        }
        // 4,000 slots round up to 8,192 buckets. Asking for that many
        // again would leave the same table eligible to trim on every tick.
        window.rebuild(4000);
        let before = window.index.num_buckets();
        window.trim();
        let after = window.index.num_buckets();
        assert!(after < before);
        window.trim();
        assert_eq!(after, window.index.num_buckets());
        assert_eq!(window.len(), 2000);
    }

    #[test]
    fn updates_at_a_full_index_do_not_double_its_allocation() {
        let mut window = Window::default();
        *window.mask_or_insert(Uuid::nil()).1 = 9;
        let capacity = window.capacity();
        for i in 1..capacity {
            *window.mask_or_insert(Uuid::from_u128(i as u128)).1 = 1;
        }
        assert_eq!(*window.mask_or_insert(Uuid::nil()).1, 9);
        assert_eq!(window.capacity(), capacity);
    }
}
