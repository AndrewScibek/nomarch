use crate::pipeline::Pipeline;
use serde::Deserialize;
use std::collections::HashSet;
use std::fs::File;
use std::io;

#[derive(Deserialize, Debug)]
pub struct Config {
    pub version: String,
    pub pipelines: Vec<Pipeline>,
}

pub fn load() -> io::Result<Config> {
    info!("loading config from config.json");
    let file = File::open("config.json")?;
    let config: Config = serde_json::from_reader(io::BufReader::new(file))?;
    config
        .validate()
        .map_err(|message| io::Error::new(io::ErrorKind::InvalidData, message))?;
    Ok(config)
}

impl Config {
    // Validate the entire configuration before spawning any processors. Each
    // service needs a distinct bit, and each pipeline needs a unique queue.
    fn validate(&self) -> Result<(), String> {
        if self.pipelines.is_empty() {
            return Err("at least one pipeline is required".into());
        }
        let mut pipelines = HashSet::new();
        for pipeline in &self.pipelines {
            let name = &pipeline.name;
            if name.trim().is_empty() || !pipelines.insert(name) {
                return Err(format!("empty or duplicate pipeline name {:?}", name));
            }
            if pipeline.max_seconds_to_reach_end == 0 {
                return Err(format!(
                    "{}: max_seconds_to_reach_end must be positive",
                    name
                ));
            }
            if !(1..=u32::BITS as usize).contains(&pipeline.services.len()) {
                return Err(format!("{}: expected 1 to 32 services", name));
            }
            let mut services = HashSet::new();
            for service in &pipeline.services {
                if service.name.trim().is_empty() || !services.insert(&service.name) {
                    return Err(format!(
                        "{}: empty or duplicate service name {:?}",
                        name, service.name
                    ));
                }
            }
            for service in &pipeline.services {
                for child in &service.children {
                    if !services.contains(child) {
                        return Err(format!(
                            "{}: unknown child {:?} of {:?}",
                            name, child, service.name
                        ));
                    }
                }
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn metadata_logging_requires_a_boolean() {
        for invalid in [
            serde_json::json!(null),
            serde_json::json!(1),
            serde_json::json!("false"),
        ] {
            let bad = serde_json::json!({
                "name":"demo", "max_seconds_to_reach_end":5,
                "services":[{"name":"a","children":[],"required":true}],
                "log_metadata":invalid
            });
            assert!(serde_json::from_value::<Pipeline>(bad).is_err());
        }
    }

    fn sample() -> Config {
        let pipeline = |name: &str| {
            serde_json::json!({
                "name": name, "max_seconds_to_reach_end": 10,
                "services": [
                    {"name":"start","children":["end"],"required":true},
                    {"name":"end","children":[],"required":true}
                ]
            })
        };
        serde_json::from_value(serde_json::json!({
            "version":"test", "pipelines":[pipeline("a"),pipeline("b")]
        }))
        .unwrap()
    }

    #[test]
    fn sample_allows_service_names_to_recur_across_pipelines() {
        sample().validate().unwrap();
    }

    #[test]
    fn rejects_ambiguous_routes_and_invalid_windows() {
        let mut config = sample();
        config.pipelines[0].name = config.pipelines[1].name.clone();
        assert!(config
            .validate()
            .unwrap_err()
            .contains("duplicate pipeline"));
        let mut config = sample();
        let services = &mut config.pipelines[0].services;
        services[0].name = services[1].name.clone();
        assert!(config.validate().unwrap_err().contains("duplicate service"));
        let mut config = sample();
        config.pipelines[0].services[0]
            .children
            .push("missing".into());
        assert!(config.validate().unwrap_err().contains("missing"));
        let mut config = sample();
        config.pipelines[0].max_seconds_to_reach_end = 0;
        assert!(config.validate().unwrap_err().contains("positive"));
    }

    #[test]
    fn accepts_high_bit_but_rejects_overflow() {
        let mut config = sample();
        config.pipelines[0].services = (0..32)
            .map(|n| crate::pipeline::Service {
                name: n.to_string(),
                required: true,
                children: vec![],
            })
            .collect();
        config.validate().unwrap();
        assert_eq!(config.pipelines[0].required_services_mask(), u32::MAX);
        config.pipelines[0].services.push(crate::pipeline::Service {
            name: "overflow".into(),
            required: true,
            children: vec![],
        });
        assert!(config.validate().unwrap_err().contains("32"));
    }
}
