# Como Subir o Painel na Oracle Cloud (Always Free)

Guia passo a passo para hospedar o **Painel Gadia Representações — Estoque Incopisos** em uma VM gratuita da **Oracle Cloud Infrastructure (OCI)**, já evitando os erros mais comuns da Oracle (capacidade de instância e firewall `iptables`).

---

## 1. Criar a VM na Oracle Cloud

1. No painel da OCI, acesse **Compute → Instances → Create instance**.
2. **Imagem:** `Canonical Ubuntu 24.04` (ou `22.04`).
3. **Shape (máquina):**
   - **Recomendado (Always Free):** `VM.Standard.A1.Flex` (ARM Ampere) com **1 ou 2 OCPUs** e **6 a 12 GB de RAM**. Roda Chromium + Playwright com folga.
   - **Se der erro "Out of host capacity" na A1.Flex:**
     - Tente mudar o **Availability Domain (AD)** ou reduzir para `1 OCPU / 6 GB RAM`.
     - Ou use `VM.Standard.E2.1.Micro` (1 GB RAM, Always Free) — neste caso, faça o passo de **Swap** abaixo.
4. **Networking:** marque **Assign a public IPv4 address**.
5. **SSH Keys:** clique em **Save private key** (salve o arquivo `.key` em local seguro no seu PC).
6. Clique em **Create** e anote o **Public IP address** da VM.

---

## 2. Liberar Portas na Oracle (Passo Crítico — 2 Camadas!)

Na Oracle Cloud o tráfego HTTP/HTTPS precisa ser liberado em **dois lugares**:

### Camada A — Painel Web da Oracle (VCN)
1. Na página da sua instância, clique no link da **Subnet** (em *Primary VNIC*).
2. Clique na **Default Security List**.
3. Clique em **Add Ingress Rules** e adicione:
   - **Source CIDR:** `0.0.0.0/0`
   - **IP Protocol:** `TCP`
   - **Destination Port Range:** `80,443`
   - **Description:** `HTTP e HTTPS`

### Camada B — Firewall interno do Ubuntu na VM (via SSH)
Conecte na VM pelo PowerShell do seu PC:

```powershell
ssh -i "C:\caminho\da\sua-chave.key" ubuntu@SEU_IP_PUBLICO
```

Dentro da VM, libere as portas `80` e `443` no `iptables` (a imagem Ubuntu da OCI bloqueia por padrão):

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

---

## 3. (Apenas se usou a VM Micro de 1 GB RAM) Criar 2 GB de Swap

Se sua VM for a `E2.1.Micro` (1 GB de RAM), crie swap para o Playwright/Chromium não ficar sem memória:

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

---

## 4. Instalar Dependências e Clonar o Projeto

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl nginx apache2-utils

# Instalar uv (gerenciador Python)
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc

# Clonar o repositório
git clone https://github.com/denisflopes/incopisos-estoque.git ~/incopisos-estoque
cd ~/incopisos-estoque

# Instalar dependências Python e Chromium do Playwright
uv sync --no-dev
uv run playwright install --with-deps chromium
```

---

## 5. Configurar o `.env` no Servidor

Crie o arquivo `.env` com suas credenciais do portal (ele fica só na VM, protegido com permissão `600`):

```bash
cat <<'EOF' > ~/incopisos-estoque/.env
PORTAL_URL=http://portal.grupoincopisos.com.br/grupo/index.php?id_cia=8
PORTAL_USER=SEU_USUARIO
PORTAL_PASSWORD=SUA_SENHA
PORTAL_SISTEMA=PED
FILTER_RELATORIO=Estoque
FILTER_REFERENCIA=EXTRA,COMERCIAL
FILTER_TAMANHO=Todos
FILTER_MARCA=INCOPISOS
FILTER_PRODUTO=
REFRESH_INTERVAL_MINUTES=15
HOST=127.0.0.1
PORT=8000
PLAYWRIGHT_CHANNEL=chromium
PLAYWRIGHT_HEADLESS=true
EOF
chmod 600 ~/incopisos-estoque/.env
```

---

## 6. Escolher o Modo de Publicação

### Opção A — Site Estático Atualizado a Cada 15 min (Mais leve e mais seguro — Recomendado)

Ideal para acesso público ou para compartilhar o link com vendedores/clientes: o Nginx serve arquivos estáticos ultrarrápidos, sem backend exposto e sem risco de ninguém mexer nas credenciais.

1. Crie a pasta web e teste o primeiro build:

```bash
sudo mkdir -p /var/www/incopisos
sudo chown -R ubuntu:ubuntu /var/www/incopisos
cd ~/incopisos-estoque
uv run python scripts/build_static.py --out /var/www/incopisos
```

2. Configure o Nginx:

```bash
sudo tee /etc/nginx/sites-available/incopisos <<'EOF'
server {
    listen 80 default_server;
    server_name _;

    root /var/www/incopisos;
    index index.html;

    location / {
        try_files $uri $uri/ =404;
    }

    location = /data/stock.json {
        add_header Cache-Control "no-cache, no-store, must-revalidate";
    }
}
EOF

sudo rm -f /etc/nginx/sites-enabled/default
sudo ln -sf /etc/nginx/sites-available/incopisos /etc/nginx/sites-enabled/incopisos
sudo nginx -t && sudo systemctl restart nginx
```

3. Agende a atualização automática a cada 15 minutos com `cron`:

```bash
crontab -e
```

Adicione esta linha no final:

```cron
*/15 * * * * cd /home/ubuntu/incopisos-estoque && /home/ubuntu/.local/bin/uv run python scripts/build_static.py --out /var/www/incopisos >> /home/ubuntu/incopisos-sync.log 2>&1
```

Pronto! Acesse `http://SEU_IP_PUBLICO`.

---

### Opção B — Painel Dinâmico FastAPI 24/7 (com botão "Atualizar" e Histórico)

Use esta opção se quiser o botão **Atualizar** rodando a coleta sob demanda direto pelo navegador.

1. Crie o serviço `systemd`:

```bash
sudo tee /etc/systemd/system/incopisos.service <<'EOF'
[Unit]
Description=Painel Estoque Incopisos - Gadia Representacoes
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/incopisos-estoque
ExecStart=/home/ubuntu/.local/bin/uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now incopisos
sudo systemctl status incopisos
```

2. (Altamente recomendado) Crie uma senha de acesso para o painel no Nginx:

```bash
sudo htpasswd -c /etc/nginx/.htpasswd gadia
```

3. Configure o Nginx como proxy reverso:

```bash
sudo tee /etc/nginx/sites-available/incopisos <<'EOF'
server {
    listen 80 default_server;
    server_name _;

    auth_basic "Gadia Representacoes - Acesso Restrito";
    auth_basic_user_file /etc/nginx/.htpasswd;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
EOF

sudo rm -f /etc/nginx/sites-enabled/default
sudo ln -sf /etc/nginx/sites-available/incopisos /etc/nginx/sites-enabled/incopisos
sudo nginx -t && sudo systemctl restart nginx
```

---

## 7. HTTPS Gratuito (Opcional, se tiver um domínio próprio)

Se você apontar um domínio (ex: `estoque.gadiarepresentacoes.com.br`) para `SEU_IP_PUBLICO` via registro DNS `A`:

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d estoque.gadiarepresentacoes.com.br
```

---

## 8. Comandos Úteis de Manutenção na VM

```bash
# Atualizar código depois de um git push
cd ~/incopisos-estoque && git pull && uv sync --no-dev

# Ver logs do serviço (Opção B)
sudo journalctl -u incopisos -f

# Ver logs da coleta agendada (Opção A)
tail -f ~/incopisos-sync.log

# Reiniciar serviço (Opção B)
sudo systemctl restart incopisos
```
