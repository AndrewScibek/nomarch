//! Validate a map of string lists without retaining keys, lists or values.
//! Serde still checks escaping, UTF-8 and types, even for duplicate keys.
use serde::de::{DeserializeSeed, Deserializer, MapAccess, SeqAccess, Visitor};
use serde::Deserialize;
use std::fmt;

#[derive(Default)]
pub(super) struct Validated;

impl<'de> Deserialize<'de> for Validated {
    fn deserialize<D: Deserializer<'de>>(decoder: D) -> Result<Self, D::Error> {
        decoder.deserialize_map(Self)
    }
}

impl<'de> Visitor<'de> for Validated {
    type Value = Self;

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str("a map")
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self, A::Error> {
        while map.next_key_seed(Tag::Text)?.is_some() {
            map.next_value_seed(Tag::List)?;
        }
        Ok(self)
    }
}

enum Tag {
    Text,
    List,
}

impl<'de> DeserializeSeed<'de> for Tag {
    type Value = ();

    fn deserialize<D: Deserializer<'de>>(self, decoder: D) -> Result<(), D::Error> {
        match self {
            Self::Text => decoder.deserialize_str(self),
            Self::List => decoder.deserialize_seq(self),
        }
    }
}

impl<'de> Visitor<'de> for Tag {
    type Value = ();

    fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str(match self {
            Self::Text => "a string",
            Self::List => "a sequence",
        })
    }

    fn visit_str<E: serde::de::Error>(self, _: &str) -> Result<(), E> {
        Ok(())
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut list: A) -> Result<(), A::Error> {
        while list.next_element_seed(Tag::Text)?.is_some() {}
        Ok(())
    }
}
