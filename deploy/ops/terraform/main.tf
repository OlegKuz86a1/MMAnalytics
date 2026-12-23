variable "providers_enabled" {
  type    = list(string)
  default = []
  validation {
    condition     = alltrue([for k in var.providers_enabled : contains(["checko", "exa", "tavily"], k)])
    error_message = "Unknown registry or search service."
  }
}

variable "hostname" {
  type    = string
  default = "example.invalid"
  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", var.hostname))
    error_message = "Use a plain DNS name."
  }
}

variable "llm_port" {
  type    = number
  default = 8090
  validation {
    condition     = contains([8090, 11434], var.llm_port)
    error_message = "Unsupported inference port."
  }
}

variable "target" {
  type = string
  validation {
    condition     = contains(["demo", "production", "workspace"], var.target)
    error_message = "Choose demo, production or workspace."
  }
}

variable "release" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{12}-[0-9]{1,20}$", var.release))
    error_message = "Use an immutable release tag."
  }
}

variable "live" {
  type    = bool
  default = false
}

variable "model" {
  type    = string
  default = "qwen4"
  validation {
    condition     = contains(["qwen4", "qwen3.5:27b-q4_K_M"], var.model)
    error_message = "Select an approved local model."
  }
}

variable "revision" {
  type    = string
  default = ""
  validation {
    condition     = var.revision == "" || can(regex("^[a-f0-9]{64}$", var.revision))
    error_message = "The model fingerprint must be a SHA-256 digest."
  }
}

variable "gliner" {
  type    = bool
  default = false
}

variable "nli" {
  type    = bool
  default = false
}

variable "concurrency" {
  type    = number
  default = 1
  validation {
    condition     = contains([1, 2, 3], var.concurrency)
    error_message = "Choose 1, 2 or 3 workers."
  }
}

variable "weights" {
  type    = string
  default = "/srv/mma-expert/weights"
  validation {
    condition     = can(regex("^/(srv|opt|home)/[a-zA-Z0-9_/-]+$", var.weights))
    error_message = "Specify a dedicated model directory."
  }
}

locals {
  public        = var.target == "production"
  workspace     = var.target == "workspace"
  port          = local.public ? 18180 : (local.workspace ? 18182 : 18181)
  registry_keys = [for k in var.providers_enabled : "provider_${k}" if local.workspace]
  registry_env  = { for k in var.providers_enabled : "MMA_DECK_${upper(k)}_API_KEY_FILE" => "/run/secrets/provider_${k}" if local.workspace }
  workspace_gateway = {
    MMA_WORKSPACE_ENABLED       = "true"
    MMA_WORKSPACE_USER          = "analyst"
    MMA_WORKSPACE_PASSWORD_FILE = "/run/secrets/workspace_password"
    MMA_WORKSPACE_KEY_FILE      = "/run/secrets/workspace_key"
  }
  workspace_worker = {
    MMA_WORKSPACE_ENABLED       = "true"
    MMA_WORKSPACE_KEY_FILE      = "/run/secrets/workspace_key"
    MMA_DECK_AUTO               = contains(var.providers_enabled, "checko") ? "1" : "0"
    MMA_AUDIT_DATABASE_URL_FILE = "/run/secrets/workspace_db"
    MMA_AUDIT_HMAC_KEY_FILE     = "/run/secrets/workspace_hmac"
    PITCHDECK_DATA_DIR          = "/data/pitchdeck"
    MMA_PUBLIC_RESEARCH_DIR     = "/data/public-research"
    KNOWLEDGE_OBJECTS_ROOT      = "/data/knowledge-objects"
    MARKET_DB_PATH              = "/data/market.db"
  }
  origin = local.public ? "https://${var.hostname}" : "http://127.0.0.1:${local.port}"
  common = {
    restart      = "unless-stopped"
    read_only    = true
    init         = true
    cap_drop     = ["ALL"]
    security_opt = ["no-new-privileges:true"]
    pids_limit   = 192
    logging      = { driver = "local", options = { "max-size" = "5m", "max-file" = "3" } }
    tmpfs        = ["/tmp:size=128m,mode=1777,noexec,nosuid"]
  }
  gateway = merge(local.common, {
    image       = "mma-expert-gateway:${var.release}"
    pull_policy = "never"
    ports       = ["127.0.0.1:${local.port}:8080"]
    networks    = concat(["edge", "analysis"], var.persistent ? ["storage"] : [])
    depends_on  = { for key, wait in { db = "service_healthy", redis = "service_healthy", provision = "service_completed_successfully" } : key => { condition = wait } if var.persistent }
    secrets     = var.persistent ? concat(local.gateway_secrets, local.workspace ? ["workspace_password", "workspace_key"] : []) : []
    cpus        = 1.5
    mem_limit   = "768m"
    environment = merge({
      DEMO_MODEL             = var.model
      DEMO_ORIGIN            = local.origin
      DEMO_SECURE_COOKIE     = tostring(local.public)
      DEMO_TRUST_PROXY       = tostring(local.public)
      DEMO_LIVE              = tostring(var.live)
      DEMO_WORKER_URL        = "http://worker:8000"
      DEMO_SESSION_MINUTES   = "30"
      DEMO_CONCURRENCY       = tostring(var.concurrency)
      DEMO_SESSIONS          = "128"
      DEMO_STARTS_PER_MINUTE = "5"
      DEMO_RUNS_PER_HOUR     = "3"
      DEMO_QUEUE             = "4"
      DEMO_TIMEOUT_SECONDS   = "210"
      JAVA_TOOL_OPTIONS      = "-XX:MaxRAMPercentage=65 -XX:ActiveProcessorCount=2"
    }, { for k, v in local.persistent_environment : k => v if var.persistent }, { for k, v in local.workspace_gateway : k => v if local.workspace })
  })
  worker = merge(local.common, {
    image             = "mma-expert-worker:${var.release}"
    pull_policy       = "never"
    networks          = concat(["analysis", "inference_api"], local.workspace ? ["audit", "sources"] : [])
    depends_on        = ["inference"]
    cpus              = 3
    mem_limit         = local.workspace ? "4g" : "2g"
    stop_grace_period = "45s"
    secrets           = local.workspace ? concat(["workspace_key", "workspace_db", "workspace_hmac"], local.registry_keys) : []
    volumes           = local.workspace ? ["workspace_data:/data"] : []
    environment = merge({
      MMA_INFERENCE_URL   = "http://inference:8100"
      DEMO_MODEL          = var.model
      DEMO_MODEL_REVISION = var.revision
      DEMO_GLINER         = tostring(var.gliner)
      DEMO_NLI            = tostring(var.nli)
      DEMO_CONCURRENCY    = tostring(var.concurrency)
      DEMO_LLM_TIMEOUT    = "180"
    }, local.registry_env, { for k, v in local.workspace_worker : k => v if local.workspace })
  })
  inference = merge(local.common, {
    image       = "mma-expert-inference:${var.release}"
    pull_policy = "never"
    networks    = ["inference_api", "runtime"]
    depends_on  = ["model"]
    cpus        = 4
    mem_limit   = var.gliner || var.nli ? "10g" : "2g"
    environment = {
      DEMO_MODEL              = var.model
      DEMO_ENGINE             = var.llm_port == 11434 ? "ollama" : "openai"
      DEMO_MODEL_REVISION     = var.revision
      DEMO_LLM_TIMEOUT        = "180"
      DEMO_LLM_URL            = "http://model:8090/v1"
      DEMO_GLINER             = tostring(var.gliner)
      DEMO_NLI                = tostring(var.nli)
      DEMO_CONCURRENCY        = tostring(var.concurrency)
      HF_HUB_OFFLINE          = "1"
      TRANSFORMERS_OFFLINE    = "1"
      HF_HOME                 = "/tmp/hf"
      OMP_NUM_THREADS         = "2"
      OPENBLAS_NUM_THREADS    = "1"
      TOKENIZERS_PARALLELISM  = "false"
      PYTHONDONTWRITEBYTECODE = "1"
    }
    volumes = [for name, enabled in { gliner = var.gliner, nli = var.nli } : {
      type      = "bind"
      source    = "${var.weights}/${name}"
      target    = "/models/${name}"
      read_only = true
      bind      = { create_host_path = false }
    } if enabled]
  })
  proxy = merge(local.common, {
    image      = "nginx:1.28-alpine"
    entrypoint = ["nginx", "-g", "daemon off;"]
    mem_limit  = "64m"
    cpus       = 0.30
    user       = "0:0"
  })
  bridge = {
    model = merge(local.proxy, {
      networks   = ["runtime"]
      depends_on = ["loopback"]
      volumes    = ["./model.conf:/etc/nginx/nginx.conf:ro", "bus:/bus:ro"]
    })
    loopback = merge(local.proxy, {
      network_mode = "host"
      volumes      = ["./loopback.conf:/etc/nginx/nginx.conf:ro", "bus:/bus"]
    })
    worker    = local.worker
    inference = local.inference
  }
  stack = {
    name     = "mma-expert-${var.target}"
    services = merge({ gateway = local.gateway }, { for k, v in local.bridge : k => v if var.live }, { for k, v in local.databases : k => v if var.persistent })
    secrets  = { for name in local.all_secrets : name => { file = "../credentials/${name}" } if var.persistent }
    networks = merge(
      { edge = {}, analysis = { internal = true } },
      { for k in ["inference_api", "runtime"] : k => { internal = true } if var.live },
      { for k, v in { audit = { internal = true }, sources = {} } : k => v if local.workspace },
      { for k, v in { storage = { internal = true }, localdb = {} } : k => v if var.persistent }
    )
    volumes = { for k in concat(local.workspace ? ["workspace_data"] : [], var.live ? ["bus"] : [], var.persistent ? ["db_data", "object_data", "redis_data"] : []) : k => {} }
  }
}

resource "local_file" "stack" {
  filename        = "${path.root}/compose.json"
  content         = jsonencode(local.stack)
  file_permission = "0600"
  lifecycle {
    precondition {
      condition     = !local.workspace || (var.live && var.persistent && var.model == "qwen4" && !var.gliner && !var.nli && var.llm_port == 8090)
      error_message = "Workspace requires persistent storage and the local qwen4 OpenAI endpoint."
    }
    precondition {
      condition     = !local.public || !endswith(var.hostname, ".invalid")
      error_message = "Production requires a configured public hostname."
    }
    precondition {
      condition     = var.live ? var.revision != "" : !var.gliner && !var.nli
      error_message = "Live mode requires a model fingerprint. Optional models require live mode."
    }
  }
}

resource "local_file" "bridge" {
  for_each        = var.live ? toset(["loopback", "model"]) : toset([])
  filename        = "${path.root}/${each.key}.conf"
  file_permission = "0644"
  content = templatefile("${path.module}/bridge.tftpl", {
    models_path = var.llm_port == 11434 ? "/api/tags" : "/v1/models"
    chat_path   = var.llm_port == 11434 ? "/api/chat" : "/v1/chat/completions"
    port        = var.llm_port
    listen      = each.key == "model" ? "8090" : "unix:/bus/model.sock"
    upstream    = each.key == "model" ? "unix:/bus/model.sock" : "127.0.0.1:${var.llm_port}"
  })
}

resource "local_file" "ingress" {
  filename        = "${path.root}/public-location.conf"
  file_permission = "0644"
  content         = templatefile("${path.module}/public-location.tftpl", { hostname = var.hostname })
}

output "profile" {
  value = { prepare_reader = var.persistent, persistent = var.persistent, origin = local.origin, port = local.port, release = var.release, live = var.live, model = var.model, revision = var.revision, gliner = var.gliner, nli = var.nli, concurrency = var.concurrency }
}
