# Tema 1 — Conceptos base

> Bitácora del lab Magnos · diciembre 2026
> Este tema no cuenta *qué hicimos*, sino *las piezas* con las que lo hicimos. Todo lo
> demás (montar veritas, migrar Odoo, conectar Databricks) se apoya en estas seis ideas:
> **servidor, SSH, llaves, puertos, firewall, túnel** — más **Docker**, que es donde vive
> Postgres.

---

## 1. Servidor (VPS)

Un **servidor** es un ordenador que está encendido siempre, en un centro de datos, y al que
te conectas a distancia. No tiene pantalla ni teclado: todo se hace escribiendo comandos.

**veritas** es un **VPS** (*Virtual Private Server*) alquilado en Contabo: no es una
máquina física entera para ti, sino una "porción" de una máquina grande (6 vCPU, 12 GB de
RAM). Corre **Ubuntu 24.04**, un Linux.

| Concepto | Qué es | Analogía BI |
|---|---|---|
| VPS | Un ordenador remoto, siempre encendido | Una capacidad dedicada en Power BI Service: tu espacio en una máquina de otro |
| vCPU compartida | Los núcleos se reparten con otros clientes de Contabo | Una capacidad compartida: si el vecino refresca algo pesado, tú lo notas (por eso la misma consulta tarda 13 s o 20 s) |
| Usuario Linux | Cada persona o servicio tiene su cuenta (`magnosbi`, `databricks`) | Las cuentas de un workspace, cada una con su rol |
| `root` | El superusuario, puede hacerlo todo | El administrador del tenant |
| `sudo` | "Haz esto como root, solo esta vez" (pide tu contraseña) | Elevar permisos puntualmente |

En veritas **root no puede entrar directamente**: entras como `magnosbi` y, cuando algo
necesita permisos de administrador, usas `sudo`. Así, si alguien robara tu acceso, no
tendría el control total de entrada.

---

## 2. SSH — la puerta de entrada

**SSH** (*Secure Shell*) es el protocolo para conectarse a un servidor y escribir comandos
en él, con todo el tráfico **cifrado**. Es la única puerta de veritas hacia Internet.

```
Tu PC (Windows)                                   veritas (Ubuntu)
┌──────────────┐    canal cifrado (puerto 22)    ┌──────────────┐
│ ssh lab      │ ═══════════════════════════════>│ sshd         │
│ VS Code      │                                 │ (el portero) │
└──────────────┘                                 └──────────────┘
```

- En tu PC corre el **cliente** SSH (el comando `ssh`, o VS Code por debajo).
- En veritas corre el **servidor** SSH, `sshd`: el portero que comprueba quién eres antes
  de abrirte.

Todo lo que pasa por ese canal (comandos, archivos, consultas SQL, la pantalla de VS Code)
va cifrado: quien espíe la red solo ve ruido.

### El alias `lab`

Escribir `ssh magnosbi@<ip-de-veritas> -i C:\Users\PC\.ssh\id_vps_lab` cada vez es
incómodo. Por eso existe el archivo **`C:\Users\PC\.ssh\config`**, una libreta de
direcciones:

```
Host lab
    HostName <ip-de-veritas>
    User magnosbi
    IdentityFile ~/.ssh/id_vps_lab
```

Con eso, `ssh lab` sabe a qué IP ir, con qué usuario y con qué llave. VS Code (Remote-SSH)
y el `lab-tunnel.bat` usan ese mismo alias. Es como una **conexión guardada** en Power BI:
pones el nombre y él ya sabe servidor, base de datos y credencial.

---

## 3. Llaves SSH — candado y llave

En veritas **no se entra con contraseña**, se entra con un **par de llaves**. Son dos
archivos que se generan juntos y que solo funcionan juntos:

| Archivo | Nombre | Dónde vive | Se comparte |
|---|---|---|---|
| Llave **privada** | `id_vps_lab` | Solo en tu PC | **Nunca**. Quien la tenga, es tú |
| Llave **pública** | `id_vps_lab.pub` | En veritas, en `~/.ssh/authorized_keys` | Sí, sin miedo |

**La analogía:** la llave pública es un **candado** que repartes; la privada es la **única
llave** que lo abre. Puedes poner tu candado en mil servidores; solo tú puedes abrirlos.

Cómo funciona al conectar:

1. El portero de veritas mira en `authorized_keys`: "tengo el candado de esta persona".
2. Te lanza un reto que solo se resuelve con la llave privada.
3. Tu PC lo resuelve **sin enviar la llave** (solo envía la respuesta).
4. Respuesta correcta → pasas.

**La passphrase** es una contraseña *sobre la llave privada*: si te roban el archivo, sin
la passphrase no sirve. Por eso a veces te la pide al conectar.

### Todas las llaves que usamos en el lab

| Llave | Para qué | Candado puesto en |
|---|---|---|
| `id_vps_lab` (tu PC) | Que tú entres en veritas | `authorized_keys` de `magnosbi` |
| `id_repo_odoo` (veritas) | Que veritas lea y escriba en GitHub (**deploy key**) | El repo `maximus-odoo-dev` en GitHub |
| `.lab_ssh_key` (Databricks) | Que Databricks abra un túnel a Postgres | `authorized_keys` del usuario `databricks`, **con restricciones** |

Fíjate en la tercera: el candado de Databricks lleva delante esta línea:

```
restrict,port-forwarding,permitopen="127.0.0.1:5432" ssh-ed25519 AAAA... databricks-lab
```

Traducción: *"esta llave abre la puerta, pero lo recorta todo (`restrict`: sin consola,
sin reenvíos extra), salvo los túneles (`port-forwarding`), y solo hacia el Postgres
(`permitopen`)"*. Además, el usuario `databricks` tiene como shell `nologin`: aunque
intentara ejecutar un comando, Linux le contesta "esta cuenta no puede iniciar sesión". Es como una tarjeta de acceso a un edificio que **solo abre la
sala de servidores**: entra, pero no puede ir a ninguna otra planta.

### La privada contiene la pública (y no al revés)

El archivo de la llave privada lleva dentro la pública: `ssh-keygen -y -f id_vps_lab` la
regenera. Al revés es imposible en la práctica. Por eso **solo hay que proteger la privada**.

- **Una llave por dispositivo, no por servidor**: con una llave entras en todos los
  servidores que tengan su candado; un portátil nuevo genera *su* llave.
- **Lab y producción con llaves distintas.** GitHub obliga a una *deploy key* por repo.

### Dónde se pone el candado

En la casa del usuario con el que entras: `/home/<usuario>/.ssh/authorized_keys`, una
línea por candado, permisos 700 (carpeta) y 600 (archivo). Un solo portero (`sshd`) para
todos: mira en la casa de quien dice ser. Las casas están aisladas entre sí. Se coloca desde
el panel del proveedor al crear el servidor, con `ssh-copy-id`, o a mano añadiendo una línea.

### Anatomía de una línea de authorized_keys

```
restrict,port-forwarding,permitopen="127.0.0.1:5432" ssh-ed25519 AAAAC3Nz… databricks-lab
└────────────── condiciones ───────────────────────┘ └── tipo ──┘ └ llave ┘ └ comentario ┘
```

`127.0.0.1` no es el nombre del servidor: es "yo mismo", visto desde veritas. Condiciones
delante, candado detrás; una línea sin condiciones (como la tuya) da acceso completo.

### Dos cerraduras: SSH y Postgres

Postgres no usa llaves SSH: tiene **roles** con contraseña que viven dentro de la base de
datos. Databricks pasa la puerta con `databricks` + su llave, y abre la caja con
`databricks_ro` + su contraseña (solo lectura).

### La huella (fingerprint) — ¿estoy hablando con el servidor correcto?

Las llaves tú → servidor demuestran **quién eres tú**. Pero también hay que comprobar
**quién es el servidor** (que nadie se haya hecho pasar por veritas). Para eso el servidor
tiene su propia llave, y su resumen es la **huella**:

```
The authenticity of host 'lab' can't be established.
ED25519 key fingerprint is SHA256:5k5Qkj...
Are you sure you want to continue connecting (yes/no)?
```

La primera vez que conectas, SSH te enseña la huella y te pregunta. Si dices `yes`, la
guarda en **`known_hosts`** y las siguientes veces la compara en silencio. Si un día
cambiara, SSH se niega a conectar y avisa: alguien podría estar en medio.

El notebook de Databricks hace esto mismo **a mano**: tiene la huella de veritas escrita en
el código y aborta si el servidor que responde no la tiene.

---

## 4. Puertos — las extensiones de la centralita

Una IP identifica **una máquina**. Pero en una máquina corren muchos programas a la vez:
¿cómo sabe un mensaje a cuál va? Por el **puerto**, un número de 0 a 65535.

**Analogía:** la IP es el **número de teléfono de la empresa**; el puerto es la
**extensión**. Llamas a la centralita de veritas y pides la extensión 5432: te pasan con
Postgres.

| Puerto | Quién atiende | En el lab |
|---|---|---|
| 22 | SSH (`sshd`) | La única puerta abierta a Internet |
| 5432 | PostgreSQL | La base `maximus` (en Docker) |
| 8069 | Odoo | La web de Odoo dev (en Docker) |
| 8020 | Login OAuth de Databricks | Lo reenviamos una sola vez para iniciar sesión |
| 15433 | (tu PC) el túnel del `.bat` | Por donde entran pgAdmin y Power BI |

### Las tres direcciones que hay que distinguir

Un programa no solo elige puerto; elige también **en qué dirección escucha**:

| Dirección | Significa | Quién puede llamar |
|---|---|---|
| `127.0.0.1` (*localhost*) | "Solo desde dentro de esta máquina" | Solo programas de veritas |
| `0.0.0.0` | "Desde cualquier sitio" | Cualquiera que llegue a la máquina |
| IP pública | La dirección de veritas en Internet | Todo el mundo, si el firewall deja |

`127.0.0.1` es como una **extensión interna**: solo se puede marcar desde los teléfonos de
la propia oficina. Postgres y Odoo en veritas escuchan **solo en 127.0.0.1**. Desde
Internet no se puede llamar a esa extensión… salvo por un túnel (sección 6).

---

## 5. Firewall (ufw) — el portero de la centralita

Un **firewall** decide qué llamadas entrantes se aceptan. En veritas usamos **ufw**
(*Uncomplicated Firewall*), configurado así:

```
Todo lo entrante: DENEGADO
Excepto:          puerto 22 (SSH)
```

Es decir, desde Internet **solo se puede hablar con el portero SSH**. Y el portero solo
abre a quien tenga una llave autorizada.

**¿Por qué no abrir el 5432 y ya?** Porque entonces Postgres quedaría expuesto a Internet:
miles de robots prueban contraseñas en ese puerto cada día. Con una sola puerta (22) que
además no acepta contraseñas, la superficie de ataque es mínima. Todo lo demás se alcanza
**por dentro** de esa puerta, con túneles.

---

## 6. Túnel SSH — la teoría

Este es el concepto que más usamos y el que más confunde, así que vamos despacio.

### El problema

- Postgres está en veritas, escuchando en `127.0.0.1:5432` → solo acepta llamadas **desde
  dentro** de veritas.
- pgAdmin está en tu PC → está **fuera**.
- El firewall solo deja pasar el puerto 22.

¿Cómo habla pgAdmin con Postgres sin abrir puertos?

### La idea

Ya tienes un canal cifrado y autorizado con veritas: la conexión SSH. Un **túnel** consiste
en **meter otra conversación dentro de ese canal**. Es una **tubería dentro de otra
tubería**:

```
          TU PC                                         VERITAS
┌─────────────────────────┐                   ┌─────────────────────────┐
│                         │                   │                         │
│  pgAdmin                │                   │            Postgres     │
│     │                   │                   │               ▲         │
│     ▼                   │   SSH, puerto 22  │               │         │
│  localhost:15433 ───────╫═══════════════════╫──────► 127.0.0.1:5432   │
│  (entrada del túnel)    │   (canal cifrado) │     (salida del túnel)  │
└─────────────────────────┘                   └─────────────────────────┘
```

1. El cliente SSH abre en **tu PC** un puerto falso, `15433` (la boca del túnel).
2. pgAdmin se conecta a `localhost:15433` creyendo que ahí hay un Postgres.
3. SSH recoge todo lo que entra por ese puerto, lo mete **cifrado** por el canal del
   puerto 22 y lo entrega al otro lado.
4. En veritas, el `sshd` lo saca de la tubería y llama a `127.0.0.1:5432` **desde dentro**.
   Para Postgres, la llamada viene de la propia máquina: la acepta.
5. Las respuestas hacen el camino inverso.

**Analogía:** es como una **VPN de un solo uso y para un solo destino**. No abres la
oficina a Internet; abres un pasillo privado desde tu mesa hasta una sola puerta de dentro.

### Por qué es seguro

- **No se abre ningún puerto nuevo** en veritas: todo pasa por el 22, que ya estaba.
- **Hay que autenticarse** con llave para abrir el túnel: sin llave no hay tubería.
- **Va cifrado** de punta a punta: aunque Postgres hable en claro, por Internet viaja
  dentro de SSH.
- **El destino es fijo**: el túnel lleva a un sitio concreto (y para el usuario
  `databricks`, `permitopen` impide pedir cualquier otro).

### La sintaxis: `-L` (reenvío local)

```
ssh -L 15433:127.0.0.1:5432 lab
       └─┬─┘ └────┬────┘ └┬─┘ └┬┘
         │        │       │    └─ a qué servidor SSH me conecto (la tubería)
         │        │       └────── a qué puerto llamar AL OTRO LADO
         │        └────────────── a qué dirección llamar AL OTRO LADO (visto desde veritas)
         └─────────────────────── qué puerto abro EN MI PC (la boca del túnel)
```

Regla para recordarlo: **"lo de la izquierda es mío; lo de la derecha es suyo"**.
`127.0.0.1` a la derecha significa "localhost **de veritas**", no de tu PC.

Otras opciones del `.bat`:

| Opción | Para qué |
|---|---|
| `-N` | No abras una consola remota: solo mantén el túnel |
| `-C` | Comprime lo que viaja (ayuda con resultados grandes) |
| `-o ServerAliveInterval=60` | Un "sigo aquí" cada minuto para que no se corte por inactividad |
| `-o ExitOnForwardFailure=yes` | Si el 15433 está ocupado, falla y avisa (en vez de quedarse abierto sin hacer nada) |

### Los tres túneles del lab

Es **la misma técnica** tres veces, con distinto cliente:

| Túnel | Cliente | Boca (origen) | Destino en veritas | Cuándo existe |
|---|---|---|---|---|
| **Panel Ports de VS Code** | VS Code (Remote-SSH) | `localhost:8070` en tu PC | `127.0.0.1:8069` (Odoo) | Mientras VS Code esté abierto y conectado |
| **`lab-tunnel.bat`** | `ssh` de Windows | `localhost:15433` en tu PC | `127.0.0.1:5432` (Postgres) | Mientras la ventana del `.bat` esté abierta |
| **Notebook de Databricks** | `paramiko` (SSH escrito en Python) | `127.0.0.1:15433` en la máquina serverless | `127.0.0.1:5432` (Postgres) | Mientras corre la celda |

Y un caso que **no necesita túnel**: la extensión PostgreSQL de VS Code. Como VS Code
Remote-SSH ejecuta las extensiones *dentro de veritas*, la extensión ya está "dentro de la
oficina" y marca la extensión interna directamente: `127.0.0.1:5432`.

```
pgAdmin (tu PC)          → necesita túnel   → localhost:15433
Power BI (tu PC)         → necesita túnel   → localhost:15433
Databricks (en AWS)      → necesita túnel   → túnel propio en el notebook
Extensión VS Code (en veritas) → no lo necesita → 127.0.0.1:5432
```

**La pregunta que lo resuelve todo:** *¿dónde se está ejecutando el programa que quiere
conectarse?* Si está dentro de veritas, llama directo. Si está fuera, necesita túnel.

---

## 7. Docker — Postgres y Odoo en cajas

Postgres y Odoo no están instalados "a pelo" en veritas: viven dentro de **contenedores
Docker**.

| Concepto | Qué es | Analogía BI |
|---|---|---|
| **Imagen** | Una plantilla congelada: "Postgres 15 con todo lo que necesita" | Una **plantilla .pbit**: la estructura, sin tus datos |
| **Contenedor** | Una imagen en marcha, aislada del resto | Un informe abierto creado desde esa plantilla |
| **Volumen** | Carpeta donde el contenedor guarda datos que deben sobrevivir | El origen de datos: el informe se puede cerrar y abrir, los datos siguen ahí |
| **`docker-compose.yml`** | Un archivo que describe varios contenedores y cómo se conectan | Un **PBIP** de infraestructura: todo descrito en texto, versionado en Git |
| **Red de compose** | Una red privada entre los contenedores del proyecto | Dentro de ella, Odoo llama a Postgres por su nombre: `db` |

En `maximus-odoo-dev/docker-compose.yml` hay dos servicios: **`db`** (Postgres 15) y
**`odoo`** (Odoo 16 Enterprise). Se levantan con `docker compose up -d` y se paran con
`docker compose stop`.

**¿Por qué Docker?** Porque el entorno queda descrito en un archivo: cualquier máquina con
Docker levanta *exactamente* el mismo Odoo y el mismo Postgres. Así pasamos de WSL a
veritas sin reinstalar nada a mano.

### El detalle importante: Docker se salta el firewall

Para que un contenedor sea accesible desde fuera, se **publica** un puerto:

```yaml
ports:
  - "5432:5432"            # ❌ escucha en 0.0.0.0: TODO Internet
  - "127.0.0.1:5432:5432"  # ✅ escucha solo en localhost de veritas
```

Docker abre esos puertos escribiendo sus propias reglas de red, **por delante de ufw**. Es
decir: aunque ufw diga "solo el 22", un `"5432:5432"` dejaría Postgres abierto a Internet
igualmente, y ufw ni se enteraría.

Por eso en el compose los dos puertos llevan delante `127.0.0.1:`

```yaml
  db:
    ports:
      - "127.0.0.1:5432:5432"   # Postgres: solo desde dentro de veritas
  odoo:
    ports:
      - "127.0.0.1:8069:8069"   # Odoo: solo desde dentro de veritas
```

Resultado: ambos servicios son **extensiones internas**, y desde fuera solo se llega por
túnel. (Este cambio es el commit `c176464` del repo `maximus-odoo-dev`.)

---

## 8. Todo junto

```
                         INTERNET
                            │
                 solo puerto 22 (ufw)
                            │
┌───────────────────────────▼──────────────────────────────────┐
│ VERITAS                   sshd (portero, solo llaves)          │
│                              │                                 │
│        ┌─────────────────────┼──────────────────────┐          │
│        │ túneles: salen dentro y llaman a localhost │          │
│        ▼                     ▼                      ▼          │
│  127.0.0.1:8069        127.0.0.1:5432         VS Code server   │
│  ┌──────────┐          ┌──────────┐           (extensiones:    │
│  │ Odoo     │─── red ──│ Postgres │◄──────────  PostgreSQL,    │
│  │ (docker) │  compose │ (docker) │  directo    Databricks,    │
│  └──────────┘   "db"   └──────────┘             Claude Code)   │
└──────────────────────────────────────────────────────────────┘
       ▲                       ▲                       ▲
  Navegador (8070)      pgAdmin / Power BI      Databricks serverless
  vía panel Ports       vía lab-tunnel.bat      vía túnel paramiko
  de VS Code            (localhost:15433)       (usuario databricks)
```

---

## Repaso rápido

Intenta responder sin mirar arriba:

1. ¿Qué archivo **nunca** debe salir de tu PC: `id_vps_lab` o `id_vps_lab.pub`?
2. ¿Qué te está preguntando SSH cuando dice *"The authenticity of host can't be
   established"*? ¿Dónde guarda la respuesta?
3. En `ssh -L 15433:127.0.0.1:5432 lab`, el `127.0.0.1`, ¿es tu PC o veritas?
4. ¿Por qué pgAdmin necesita el `.bat` pero la extensión PostgreSQL de VS Code no?
5. Si en el compose pusieras `"5432:5432"`, ¿protegería ufw a Postgres? ¿Por qué?
6. ¿Qué hace cada parte de la línea `restrict,port-forwarding,permitopen=...` del usuario
   `databricks`?

<details>
<summary>Respuestas</summary>

1. `id_vps_lab` (la privada). La `.pub` es el candado: se reparte sin problema.
2. Te pide confirmar la identidad **del servidor** (su huella). La guarda en `known_hosts`
   y desde entonces la compara cada vez.
3. Veritas. Lo de la izquierda del `-L` es tuyo; lo de la derecha, del otro lado.
4. pgAdmin corre en tu PC (fuera); la extensión corre dentro de veritas, porque Remote-SSH
   ejecuta las extensiones en el servidor.
5. No. Docker escribe sus reglas por delante de ufw: Postgres quedaría abierto a Internet.
6. `restrict` lo recorta todo (consola, reenvíos extra); `port-forwarding` vuelve a
   permitir solo los túneles; `permitopen` limita esos túneles a `127.0.0.1:5432`. Y aparte,
   el shell `nologin` impide ejecutar comandos.

</details>
