use serde::de::{DeserializeSeed, Deserializer, Error, SeqAccess, Visitor};
use std::fmt;
use uuid::Uuid;

// JSON still owns quoting and escape processing. A UUID can only contain
// ASCII, so the UUID parser already rejects every non-UTF-8 byte. Asking
// Serde for decoded bytes avoids validating the same payload twice.
struct Id;

impl<'de> DeserializeSeed<'de> for Id {
    type Value = Uuid;

    fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Uuid, D::Error> {
        deserializer.deserialize_bytes(self)
    }
}

impl Visitor<'_> for Id {
    type Value = Uuid;

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a formatted UUID string")
    }

    fn visit_bytes<E: Error>(self, bytes: &[u8]) -> Result<Uuid, E> {
        Uuid::try_parse_ascii(bytes).map_err(E::custom)
    }

    fn visit_str<E: Error>(self, value: &str) -> Result<Uuid, E> {
        self.visit_bytes(value.as_bytes())
    }
}

struct Events;

impl<'de> Visitor<'de> for Events {
    type Value = Vec<Uuid>;

    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("an array of UUID strings")
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Vec<Uuid>, A::Error> {
        let mut ids = Vec::new();
        while let Some(id) = seq.next_element_seed(Id)? {
            ids.push(id);
        }
        Ok(ids)
    }
}

pub(super) fn deserialize<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<Vec<Uuid>, D::Error> {
    deserializer.deserialize_seq(Events)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::EventRequest;

    #[test]
    fn accepts_all_uuid_forms_and_json_escapes() {
        let id = Uuid::from_u128(0x7b074f61_91d6_44f6_88ee_838a324668b2);
        let json = format!(
            r#"{{"pipeline":"p","service":"s","events":["{id}","{}","{}","{}","{}","{}"]}}"#,
            id.simple(),
            id.braced(),
            id.urn(),
            id.to_string().to_ascii_uppercase(),
            id.to_string().replace('-', r"\u002d")
        );
        let request: EventRequest = serde_json::from_slice(json.as_bytes()).unwrap();
        assert_eq!(request.events, vec![id; 6]);
    }

    #[test]
    fn rejects_non_strings_and_invalid_bytes_instead_of_admitting_partial_data() {
        let json = |value: &str| {
            format!(
                r#"{{"pipeline":"p","service":"s","events":["{}",{value}]}}"#,
                Uuid::nil()
            )
        };
        // deserialize_bytes can delegate JSON arrays to a visitor. Even an
        // array of 32 valid hex bytes must remain invalid as an event ID.
        let array = format!("[{}]", ["48"; 32].join(","));
        for value in [&array[..], "null", r#""\ud800""#, r#""invalid""#] {
            assert!(serde_json::from_slice::<EventRequest>(json(value).as_bytes()).is_err());
        }
        let mut bytes = json(&format!(r#""{}""#, Uuid::nil())).into_bytes();
        let last_digit = bytes.len() - 4;
        bytes[last_digit] = 0xff;
        assert!(serde_json::from_slice::<EventRequest>(&bytes).is_err());
    }
}
