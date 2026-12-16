use serde::Deserialize;

#[derive(Deserialize, Clone, Debug)]
pub struct Pipeline {
    pub name: String,
    pub max_seconds_to_reach_end: u64,
    pub max_tracked_events: Option<std::num::NonZeroUsize>,
    #[serde(default = "default_logging")]
    pub log_completions: bool,
    #[serde(default = "default_logging")]
    pub log_metadata: bool,
    pub services: Vec<Service>,
}

// Preserve both kinds of output for existing configurations.
fn default_logging() -> bool {
    true
}

impl Pipeline {
    pub fn required_services_mask(&self) -> u32 {
        let mut mask = 0;
        for (pos, e) in self.services.iter().enumerate() {
            if e.required {
                mask |= 1 << pos;
            }
        }
        mask
    }
}

#[derive(Deserialize, Clone, Debug)]
pub struct Service {
    pub name: String,
    pub children: Vec<String>,
    pub required: bool,
}
