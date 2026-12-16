import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import {
  ArrowDown, ArrowLeft, ArrowRight, Avatar, Bell, Box, Calendar, Camera, Check, Checked,
  CircleCheck, CirclePlus, Clock, Close, Coin, Collection, Connection, CopyDocument,
  DataAnalysis, Delete, Document, Download, Edit, EditPen, Expand, Files, Filter, Finished,
  Fold, Guide, HomeFilled, House, InfoFilled, Iphone, Key, Link, List, Loading, Location,
  Lock, MagicStick, Menu, Message, Money, Monitor, More, MoreFilled, MuteNotification,
  Notebook, Open, Plus, Printer, Promotion, QuestionFilled, Refresh, Remove, Right, Search,
  Sell, Setting, Stamp, Switch, SwitchButton, Tickets, Timer, Top, TopRight, Trophy, Upload,
  User, UserFilled, View, Warning, WarningFilled
} from '@element-plus/icons-vue'
import App from './App.vue'
import i18n from './i18n'
import router from './router'
import './style.css'

const ICONS = {
  ArrowDown, ArrowLeft, ArrowRight, Avatar, Bell, Box, Calendar, Camera, Check, Checked,
  CircleCheck, CirclePlus, Clock, Close, Coin, Collection, Connection, CopyDocument,
  DataAnalysis, Delete, Document, Download, Edit, EditPen, Expand, Files, Filter, Finished,
  Fold, Guide, HomeFilled, House, InfoFilled, Iphone, Key, Link, List, Loading, Location,
  Lock, MagicStick, Menu, Message, Money, Monitor, More, MoreFilled, MuteNotification,
  Notebook, Open, Plus, Printer, Promotion, QuestionFilled, Refresh, Remove, Right, Search,
  Sell, Setting, Stamp, Switch, SwitchButton, Tickets, Timer, Top, TopRight, Trophy, Upload,
  User, UserFilled, View, Warning, WarningFilled
}

const app = createApp(App)
for (const [k, c] of Object.entries(ICONS)) app.component(k, c)
app.use(ElementPlus)
app.use(i18n)
app.use(router)
app.mount('#app')
