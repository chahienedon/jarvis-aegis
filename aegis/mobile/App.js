import React, { useState, useEffect } from 'react';
import { NavigationContainer } from '@react-navigation/native';
import { createStackNavigator } from '@react-navigation/stack';
import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { Text, View, TextInput, TouchableOpacity, FlatList, Alert, ActivityIndicator, StyleSheet, StatusBar } from 'react-native';

const API_BASE = 'http://YOUR_SERVER_IP:8765';
const Tab = createBottomTabNavigator();
const Stack = createStackNavigator();

/* ---- Console Screen ---- */
function ConsoleScreen({ navigation }) {
  const [tasks, setTasks] = useState([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [connected, setConnected] = useState(false);
  const [model, setModel] = useState('...');

  useEffect(() => {
    checkConnection();
    const interval = setInterval(loadHistory, 10000);
    return () => clearInterval(interval);
  }, []);

  const checkConnection = async () => {
    try {
      const r = await fetch(`${API_BASE}/api/status`);
      const d = await r.json();
      setConnected(true);
      setModel(d.model || '?');
      loadHistory();
    } catch (e) { setConnected(false); }
  };

  const loadHistory = async () => {
    try {
      const r = await fetch(`${API_BASE}/api/session-history?n=20`);
      const d = await r.json();
      setTasks(d.sessions || []);
    } catch (e) {}
  };

  const runTask = async () => {
    if (!input.trim()) return;
    setLoading(true);
    try {
      const r = await fetch(`${API_BASE}/api/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task: input }),
      });
      const d = await r.json();
      setInput('');
      Alert.alert(d.success ? 'Success' : 'Error', (d.output || d.error || 'Done').slice(0, 500));
      loadHistory();
    } catch (e) { Alert.alert('Error', 'Connection failed'); }
    setLoading(false);
  };

  return (
    <View style={s.container}>
      <View style={s.header}>
        <Text style={s.title}>AEGIS</Text>
        <View style={[s.dot, { backgroundColor: connected ? '#46D07E' : '#F0574C' }]} />
        <Text style={s.model}>{model}</Text>
      </View>
      <FlatList
        data={tasks}
        keyExtractor={(item, i) => item.id || i.toString()}
        renderItem={({ item }) => (
          <TouchableOpacity style={s.taskCard} onPress={() => navigation.navigate('Detail', { task: item })}>
            <Text style={s.taskText} numberOfLines={2}>{item.task || item.query || 'Task'}</Text>
            <Text style={s.taskTime}>{item.timestamp || ''}</Text>
          </TouchableOpacity>
        )}
        style={s.list}
      />
      <View style={s.inputRow}>
        <TextInput style={s.input} value={input} onChangeText={setInput} placeholder="Ask Aegis..." placeholderTextColor="#5F656E" onSubmitEditing={runTask} />
        <TouchableOpacity style={s.runBtn} onPress={runTask} disabled={loading}>
          {loading ? <ActivityIndicator color="#0a0b0d" /> : <Text style={s.runBtnText}>▶</Text>}
        </TouchableOpacity>
      </View>
    </View>
  );
}

/* ---- Settings Screen ---- */
function SettingsScreen() {
  const [providers, setProviders] = useState([]);
  const [active, setActive] = useState('...');

  useEffect(() => {
    (async () => {
      try {
        const r = await fetch(`${API_BASE}/api/providers`);
        const d = await r.json();
        setProviders(d.providers || []);
        setActive(d.active || '?');
      } catch (e) {}
    })();
  }, []);

  return (
    <View style={s.container}>
      <Text style={s.sectionTitle}>Provider</Text>
      {providers.map((p, i) => (
        <View key={i} style={[s.providerCard, p.name === active && s.providerActive]}>
          <Text style={s.providerName}>{p.name}</Text>
          <Text style={s.providerStatus}>{p.healthy ? 'Online' : 'Offline'}</Text>
        </View>
      ))}
      <Text style={[s.sectionTitle, { marginTop: 20 }]}>Current Model</Text>
      <Text style={s.modelText}>{active}</Text>
    </View>
  );
}

/* ---- Task Detail Screen ---- */
function DetailScreen({ route }) {
  const { task } = route.params;
  return (
    <View style={s.container}>
      <Text style={s.sectionTitle}>Task</Text>
      <Text style={s.detailText}>{task.task || task.query || 'N/A'}</Text>
      <Text style={[s.sectionTitle, { marginTop: 16 }]}>Result</Text>
      <Text style={s.detailResult}>{task.output || task.result || 'No output'}</Text>
    </View>
  );
}

/* ---- App ---- */
export default function App() {
  return (
    <NavigationContainer>
      <StatusBar barStyle="light-content" backgroundColor="#0a0b0d" />
      <Stack.Navigator screenOptions={{ headerStyle: { backgroundColor: '#111418' }, headerTintColor: '#EDEEF0' }}>
        <Stack.Screen name="Home" component={ConsoleScreen} options={{ title: 'Aegis Console' }} />
        <Stack.Screen name="Detail" component={DetailScreen} options={{ title: 'Task Detail' }} />
        <Stack.Screen name="Settings" component={SettingsScreen} options={{ title: 'Settings' }} />
      </Stack.Navigator>
    </NavigationContainer>
  );
}

const s = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#0a0b0d', paddingTop: 8 },
  header: { flexDirection: 'row', alignItems: 'center', padding: 16, gap: 8 },
  title: { fontSize: 20, fontWeight: '700', color: '#EDEEF0', fontFamily: 'monospace' },
  dot: { width: 8, height: 8, borderRadius: 4 },
  model: { fontSize: 11, color: '#7f858e', fontFamily: 'monospace', marginLeft: 'auto' },
  list: { flex: 1, padding: 12 },
  taskCard: { backgroundColor: '#101418', borderWidth: 1, borderColor: 'rgba(255,255,255,0.06)', borderRadius: 10, padding: 12, marginBottom: 8 },
  taskText: { fontSize: 13, color: '#D4D7Dc', fontFamily: 'monospace' },
  taskTime: { fontSize: 10, color: '#5F656E', marginTop: 4 },
  inputRow: { flexDirection: 'row', padding: 12, gap: 8, paddingBottom: 30 },
  input: { flex: 1, backgroundColor: '#101418', borderWidth: 1, borderColor: 'rgba(255,255,255,0.09)', borderRadius: 10, padding: 12, color: '#EDEEF0', fontSize: 14, fontFamily: 'monospace' },
  runBtn: { width: 48, height: 48, borderRadius: 12, backgroundColor: '#E8A33D', alignItems: 'center', justifyContent: 'center' },
  runBtnText: { fontSize: 18, color: '#0a0b0d', fontWeight: '700' },
  sectionTitle: { fontSize: 14, fontWeight: '600', color: '#E8A33D', fontFamily: 'monospace', padding: 16, paddingBottom: 8 },
  providerCard: { marginHorizontal: 16, marginBottom: 8, padding: 12, backgroundColor: '#101418', borderWidth: 1, borderColor: 'rgba(255,255,255,0.06)', borderRadius: 8, flexDirection: 'row', justifyContent: 'space-between' },
  providerActive: { borderColor: '#E8A33D' },
  providerName: { color: '#D4D7Dc', fontFamily: 'monospace', fontSize: 13 },
  providerStatus: { color: '#7f858e', fontFamily: 'monospace', fontSize: 11 },
  modelText: { paddingHorizontal: 16, color: '#D4D7Dc', fontFamily: 'monospace', fontSize: 13 },
  detailText: { paddingHorizontal: 16, color: '#D4D7Dc', fontFamily: 'monospace', fontSize: 13, lineHeight: 20 },
  detailResult: { paddingHorizontal: 16, color: '#9AA0A8', fontFamily: 'monospace', fontSize: 12, lineHeight: 18 },
});
