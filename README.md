# Sistema Integrado de Captura e Triagem em Rede Local para Gerenciamento de Mídias de Ordens de Serviço

Arquitetura *offline-first* (Frontend Web + Node.js + Python) desenvolvida como Trabalho de Conclusão de Curso em **Engenharia de Computação** (Centro Universitário Jorge Amado – UJ, 2026) para automatizar a captura móvel, a verificação de integridade de transporte e o roteamento de fotos, vídeos e PDFs em laboratórios de assistência técnica.

---

## Contexto e Problema

Em laboratórios de manutenção de hardware com alto volume operacional (~367 Ordens de Serviço/mês e mais de 4.600 arquivos multimídia mensais), o fluxo manual via compartilhamento SMB (*File Explorer*) apresenta gargalos recorrentes:

- Alto tempo operacional gasto com transferência em Wi-Fi, renomeação e movimentação manual de arquivos (~18,35 h/mês no cenário base de 3 min/OS);
- Risco de corrupção silenciosa em trânsito (*bit-flip* ou gravações truncadas) em redes sem fio instáveis;
- Erros de padronização de nomenclatura e extravio de evidências entre pastas de clientes.

---

## Arquitetura da Solução

O sistema opera integralmente em **rede local privada (*offline-first*)**, sem dependência de nuvem de terceiros (alinhado às boas práticas de privacidade da LGPD), dividido em três camadas desacopladas:

```text
[Smartphone (Navegador)] ──HTTP Stream──▶ [Servidor Node.js] ──Disco Local──▶ [Motor Python]
  • HTML5 Canvas (JPEG 85%)                • Bearer Token + Sanitização        • Mutex atômico (os.mkdir)
  • hash-wasm (SHA-256 em chunks)          • req.pipe() (RAM constante)        • Stale lock recovery (PID/TTL)
  • Sem instalação de app                  • Sidecar .tmp → .sha256            • Validação hashlib (SHA-256)
                                           • Resposta 202 Accepted             • FFmpeg (>30 fps) + Roteamento

```

### 1. Frontend Web Móvel (HTML5 / JavaScript)

* Compatível com **Android Chrome** e **iOS Safari**, sem necessidade de instalar aplicativos nativos.
* **Compressão *client-side*:** fotografias comprimidas via HTML5 Canvas com fator JPEG fixo de **85%**, pré-homologado em bancada via índice SSIM.
* **Hash progressivo (`hash-wasm`):** cálculo incremental de SHA-256 em blocos (*chunks*) via WebAssembly, contornando a ausência de suporte a *streaming* na *Web Crypto API* nativa e mantendo o consumo de memória RAM constante mesmo em vídeos pesados.

### 2. Servidor Local Assíncrono (Node.js / Express)

* **Segurança básica de borda:** autenticação via *Bearer Token* (*Pre-Shared Key*) e sanitização de nomes de arquivos contra *Path Traversal*.
* **Recepção por *streams*:** gravação direta do fluxo binário em disco (`req.pipe`), evitando estouro de memória e *timeouts*.
* **Geração segura de *sidecar*:** após o término físico da gravação da mídia, o arquivo `.sha256` é escrito de forma assíncrona em `.tmp` e renomeado (`fs.promises.rename`), impedindo leituras parciais pelo motor Python sem bloquear o *event loop*.
* **Desacoplamento HTTP:** retorna `202 Accepted` ao concluir a recepção em fila, registrando métricas em `telemetria_node.csv`.

### 3. Motor de Regras Backend (Python 3.12)

* **Exclusão mútua e resiliência:** controle de concorrência por criação atômica de diretório (`os.mkdir('lock_dir')`) com gravação de `owner.json` (PID e *timestamp*) e recuperação automática de travas órfãs (*stale locks*) por verificação de processo ativo e TTL (900 s).
* **Integridade de transporte (`hashlib`):** compara o SHA-256 local com o arquivo `.sha256`. Em caso de divergência (*bit-flip*), isola a mídia e o *sidecar* em `/QUARENTENA` e dispara alerta *push* ativo para reenvio.
* **Normalização condicional de vídeo (FFmpeg):** vídeos acima de 30 fps são normalizados após a aprovação do *hash* de transporte, gravando o *hash* original validado no campo de metadados (`comment`) do arquivo resultante.
* **Roteamento e pendências:** higieniza nomes de arquivos e os move para `OS.00XXXX\FOTOS` (ou raiz da OS para PDFs). Se a pasta da OS ainda não existir, encaminha para `/PENDENTES`, emite alerta e reprocessa automaticamente nos ciclos seguintes. Todas as ações ficam auditáveis em `historico.txt`.

### Testes Unitários, Estresse e Impacto Operacional

* **Suíte `unittest` (roteamento, *bit-flip* e concorrência):** aprovação integral nos 3 cenários em **1,911 s**.
* **Teste de estresse (500 mídias simultâneas):** processamento completo em **5,9721 s** (**83,72 arquivos/s**).


## Requisitos e Execução

### Pré-requisitos

* **Node.js** 20.x LTS ou superior
* **Python** 3.12 ou superior
* **FFmpeg / FFprobe** disponíveis no `PATH` do sistema (opcional, usado na normalização de vídeos > 30 fps)

### Passos Básicos

1. **Instalar dependências do servidor Node.js:**
```bash
npm install

```


2. **Configurar caminhos e token de acesso:**
Ajuste os diretórios de recepção/clientes (`PASTA_RECEPCAO`, `PASTA_ENTRADA`, `PASTA_QUARENTENA`, `PASTA_PENDENTES`) e o `TOKEN_LAB` conforme a estrutura do servidor local.
3. **Iniciar o servidor de recepção (Node.js):**
```bash
node servidor.js

```


4. **Executar o motor de triagem (Python):**
```bash
python main.py

```


5. **Executar a suíte de testes automatizados:**
```bash
python -m unittest discover

```



---

## Escopo, Limitações e Trabalhos Futuros

* **Escopo de integridade:** o *hash* SHA-256 é calculado após a compressão via Canvas e transmitido pelo mesmo canal HTTP local; portanto, detecta **corrupção acidental de transporte**, não autenticidade criptográfica contra adulteração maliciosa.
* **Metadados EXIF:** a re-codificação via HTML5 Canvas descarta metadados EXIF originais (data da câmera/GPS), apoiando a rastreabilidade temporal nos *timestamps* do servidor (`historico.txt`).
* **Legibilidade textual:** o SSIM valida fidelidade estrutural global, mas não substitui testes específicos de legibilidade via OCR ou avaliação humana em laudos e etiquetas.
* **Evoluções planejadas:** HTTPS interno (TLS) com autenticação individual por técnico e HMAC; preservação de EXIF com duplo *hash* (pré e pós-compressão); avaliação de legibilidade via OCR (*Character Error Rate*); e retorno em tempo real ao navegador via *WebSockets* ou *polling* de status.
